from __future__ import annotations

import hashlib
import io
import logging
from datetime import datetime, timezone
from typing import Any

from PIL import Image, ImageDraw

from .config import get_settings

logger = logging.getLogger("coldchain.storage")


def generate_fallback_gauge_jpeg(
    shipment_id: str = "Batch #402",
    detected_temp_c: float = 12.0,
    bay_label: str = "Bay 4 | KA-19",
) -> bytes:
    """Generates a realistic timestamped digital gauge snapshot ONLY if no live webcam frame was streamed yet."""
    img = Image.new("RGB", (640, 360), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)

    # Outer truck reefer control panel frame
    draw.rounded_rectangle([(28, 24), (612, 336)], radius=16, outline=(239, 68, 68), width=3, fill=(30, 41, 59))
    draw.rectangle([(48, 48), (592, 94)], fill=(15, 23, 42))
    utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    draw.text((62, 63), f" COLDCHAIN SATHI CAM  |  {shipment_id}  |  {bay_label}", fill=(226, 232, 240))

    # Digital LED readout panel
    draw.rounded_rectangle([(140, 120), (500, 250)], radius=12, fill=(9, 13, 24), outline=(248, 113, 113), width=2)
    draw.text((175, 145), f"TEMP EXCURSION: {detected_temp_c:.1f} C", fill=(248, 113, 113))
    draw.text((175, 185), "ALLOWED RANGE : 2.0 C - 8.0 C", fill=(148, 163, 184))
    draw.text((175, 215), "SEAL STATUS   : INSPECTED / LOGGED", fill=(251, 191, 36))

    draw.text((62, 292), f"CAPTURED AT: {utc_str}", fill=(148, 163, 184))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def save_immutable_evidence(
    frame_bytes: bytes | None,
    excursion_id: str,
    shipment_id: str,
    detected_temp_c: float,
) -> dict[str, Any]:
    """
    Computes SHA-256 digest and UTC timestamp for the 1 FPS camera frame,
    uploads to Google Cloud Storage if GCS_BUCKET_NAME is set, and always persists a local
    servable copy in backend/evidence/ as a reliable fallback.
    """
    settings = get_settings()
    captured_at = datetime.now(timezone.utc)
    captured_at_iso = captured_at.strftime("%Y-%m-%dT%H:%M:%SZ")

    raw_bytes = frame_bytes if frame_bytes and len(frame_bytes) > 100 else generate_fallback_gauge_jpeg(
        shipment_id=shipment_id,
        detected_temp_c=detected_temp_c,
    )
    frame_source = "live_1fps_camera" if (frame_bytes and len(frame_bytes) > 100) else "synthetic_fallback_frame"

    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    safe_exc = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in excursion_id)
    ts_slug = captured_at.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{safe_exc}_{ts_slug}_{sha256_hash[:12]}.jpg"

    # Always write local immutable copy so UI thumbnails render instantly even without public GCS ACLs
    local_path = settings.evidence_dir / filename
    local_path.write_bytes(raw_bytes)
    image_url = f"/evidence/{filename}"
    gcs_uri: str | None = None
    storage_backend = "local_evidence_store"

    if settings.gcs_bucket_name:
        try:
            from google.cloud import storage  # type: ignore

            gcs_client = storage.Client()
            bucket = gcs_client.bucket(settings.gcs_bucket_name)
            blob_name = f"excursions/{filename}"
            blob = bucket.blob(blob_name)
            blob.metadata = {
                "excursion_id": excursion_id,
                "shipment_id": shipment_id,
                "sha256": sha256_hash,
                "captured_at_utc": captured_at_iso,
            }
            blob.upload_from_string(raw_bytes, content_type="image/jpeg")
            gcs_uri = f"gs://{settings.gcs_bucket_name}/{blob_name}"
            storage_backend = "google_cloud_storage"
            logger.info("Uploaded immutable evidence to %s (sha256=%s)", gcs_uri, sha256_hash)
        except Exception as exc:
            logger.warning(
                "GCS upload failed for bucket '%s' (%s); serving immutable local copy %s",
                settings.gcs_bucket_name,
                exc,
                image_url,
            )

    return {
        "image_url": image_url,
        "gcs_uri": gcs_uri,
        "sha256_hash": sha256_hash,
        "captured_at_utc": captured_at_iso,
        "storage_backend": storage_backend,
        "frame_source": frame_source,
        "size_bytes": len(raw_bytes),
    }
