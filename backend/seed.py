from __future__ import annotations

import logging
from typing import Any

from .config import get_settings
from .db import ColdChainDatabase, get_db
from .rag import embed_texts

logger = logging.getLogger("coldchain.seed")

SEED_SHIPMENTS: list[dict[str, Any]] = [
    {
        "shipment_id": "Batch #402",
        "truck_number": "KA-19",
        "bay_location": "Bay 4",
        "cargo_type": "Vaccines (mRNA)",
        "allowed_min_c": 2.0,
        "allowed_max_c": 8.0,
        "allowed_range": "2–8°C",
        "status": "IN_TRANSIT",
        "carrier": "Dakshin ColdLine Express",
        "origin": "Hyderabad Pharma SEZ",
        "destination": "Bengaluru Peenya Hub",
    },
    {
        "shipment_id": "Batch #405",
        "truck_number": "MH-12",
        "bay_location": "Bay 1",
        "cargo_type": "Insulin Glargine Pens",
        "allowed_min_c": 2.0,
        "allowed_max_c": 8.0,
        "allowed_range": "2–8°C",
        "status": "IN_TRANSIT",
        "carrier": "Western Reefer Logistics",
        "origin": "Pune Chakan Biotech Park",
        "destination": "Bengaluru Peenya Hub",
    },
    {
        "shipment_id": "Batch #409",
        "truck_number": "TN-09",
        "bay_location": "Bay 2",
        "cargo_type": "Rabies Immunoglobulin",
        "allowed_min_c": 2.0,
        "allowed_max_c": 8.0,
        "allowed_range": "2–8°C",
        "status": "IN_TRANSIT",
        "carrier": "Coromandel BioFreight",
        "origin": "Chennai Oragadam Hub",
        "destination": "Mysuru Regional Depot",
    },
    {
        "shipment_id": "Batch #412",
        "truck_number": "KA-01",
        "bay_location": "Bay 6",
        "cargo_type": "Monoclonal Antibodies (Oncology)",
        "allowed_min_c": 2.0,
        "allowed_max_c": 8.0,
        "allowed_range": "2–8°C",
        "status": "IN_TRANSIT",
        "carrier": "Nandi Pharma ColdChain",
        "origin": "Bengaluru Biocon Park",
        "destination": "Mangaluru Port Air-Cargo",
    },
    {
        "shipment_id": "Batch #418",
        "truck_number": "KA-53",
        "bay_location": "Bay 7",
        "cargo_type": "Probiotic Dairy Cultures",
        "allowed_min_c": 1.0,
        "allowed_max_c": 6.0,
        "allowed_range": "1–6°C",
        "status": "IN_TRANSIT",
        "carrier": "Malnad Fresh ColdMove",
        "origin": "Hassan Dairy Cooperative",
        "destination": "Bengaluru Whitefield Hub",
    },
    {
        "shipment_id": "Batch #421",
        "truck_number": "TS-07",
        "bay_location": "Bay 9",
        "cargo_type": "Fresh Frozen Plasma (FFP)",
        "allowed_min_c": -25.0,
        "allowed_max_c": -18.0,
        "allowed_range": "-25 to -18°C",
        "status": "IN_TRANSIT",
        "carrier": "Deccan CryoMed Transit",
        "origin": "Hyderabad Genome Valley",
        "destination": "Bengaluru Medical Center",
    },
]

SEED_COLD_BAYS: list[dict[str, Any]] = [
    {
        "bay_id": "Bay B1",
        "temp_range": "2–8°C",
        "min_temp_c": 2.0,
        "max_temp_c": 8.0,
        "status": "OCCUPIED",
        "distance_m": 90,
        "reserved_for_shipment": "Batch #398",
    },
    {
        "bay_id": "Bay B2",
        "temp_range": "2–8°C",
        "min_temp_c": 2.0,
        "max_temp_c": 8.0,
        "status": "AVAILABLE",
        "distance_m": 150,
        "reserved_for_shipment": None,
    },
    {
        "bay_id": "Bay B3",
        "temp_range": "2–8°C",
        "min_temp_c": 2.0,
        "max_temp_c": 8.0,
        "status": "AVAILABLE",
        "distance_m": 280,
        "reserved_for_shipment": None,
    },
    {
        "bay_id": "Bay F1",
        "temp_range": "-25 to -18°C",
        "min_temp_c": -25.0,
        "max_temp_c": -18.0,
        "status": "AVAILABLE",
        "distance_m": 210,
        "reserved_for_shipment": None,
    },
]

SEED_SOPS: list[dict[str, str]] = [
    {
        "sop_id": "SOP-CC-01",
        "title": "Minor Transient Pharmaceutical Excursion (>8°C for <15 Minutes)",
        "category": "Pharma 2–8°C",
        "temp_scope": "8.1–10°C (<15 mins)",
        "content": (
            "SOP-CC-01 — Minor Transient Excursion (<15 minutes): When a 2–8°C pharmaceutical reefer experiences a "
            "brief loading-door temperature rise between 8.1°C and 10.0°C lasting strictly under 15 minutes with an "
            "intact cargo seal, keep reefer doors shut, verify compressor recovery to <=8.0°C within 10 minutes, and "
            "record a routine transient note. If duration reaches or exceeds 15 minutes or temperature exceeds 10°C, "
            "immediately apply SOP-CC-04 instead."
        ),
    },
    {
        "sop_id": "SOP-CC-02",
        "title": "Sub-Zero Freezing Excursion (<2°C) for Freeze-Sensitive Vaccines & Insulin",
        "category": "Freeze Protection",
        "temp_scope": "<2.0°C",
        "content": (
            "SOP-CC-02 — Sub-Zero Freezing Excursion (<2°C): Freeze-sensitive biologics, insulin pens, and adjuvanted "
            "vaccines suffer irreversible potency loss if exposed below 2.0°C. Immediately photograph the sub-zero "
            "display, segregate pallets into a 2–8°C quarantine bay (do NOT rapid-warm), label 'DO NOT USE — FREEZE "
            "SUSPECT', and escalate to the QA Officer for Shake-Test / potency review. Field staff and AI must NEVER "
            "declare cargo safe or unsafe."
        ),
    },
    {
        "sop_id": "SOP-CC-03",
        "title": "Damaged, Broken, or Tampered Reefer Security Seal Protocol",
        "category": "Security & Chain-of-Custody",
        "temp_scope": "All Cold-Chain Cargo",
        "content": (
            "SOP-CC-03 — Broken or Damaged Security Seal: If a truck's high-security bolt or cable seal is broken, "
            "damaged, or mismatched at dock arrival, capture high-resolution camera evidence of the seal and truck "
            "plate before unloading, log an exception event, isolate pallets in a quarantine cold bay, and escalate "
            "to QA and Hub Security. If accompanied by a temperature excursion >8°C, execute jointly with SOP-CC-04."
        ),
    },
    {
        "sop_id": "SOP-CC-04",
        "title": "Pharmaceutical Excursion >8°C for >15 Minutes (Vaccines & Biologics)",
        "category": "Critical Pharma Excursion",
        "temp_scope": ">8.0°C for >15 mins (Allowed: 2–8°C)",
        "content": (
            "Pharmaceutical Excursion >8°C for >15 minutes: Immediately log excursion with visual gauge evidence, "
            "move cargo to nearest available 2–8°C quarantine bay, and escalate to authorized QA Officer. Field staff "
            "and AI must NEVER declare cargo safe or unsafe. Mandatory steps: (1) Capture timestamped SHA-256 photo "
            "of truck temperature display and seal condition; (2) Reserve nearest available 2–8°C backup cold-storage "
            "bay after spoken read-back confirmation; (3) Dispatch HIGH/CRITICAL QA Escalation ticket with status "
            "PENDING_QA_DISPOSITION."
        ),
    },
    {
        "sop_id": "SOP-CC-05",
        "title": "Reefer Compressor / Cooling Unit Mechanical Failure at Transit Dock",
        "category": "Equipment Failure",
        "temp_scope": "2–8°C Active Reefers",
        "content": (
            "SOP-CC-05 — Reefer Cooling Unit Failure: When a refrigerated truck's diesel/electric cooling unit stops "
            "running at the dock, connect shore power only if compressor is healthy; otherwise keep insulated doors "
            "closed until a backup 2–8°C cold-storage bay is reserved, cross-dock pallets via covered cold tunnel in "
            "under 10 minutes, and apply SOP-CC-04 if internal temperature rose above 8°C for >15 minutes."
        ),
    },
    {
        "sop_id": "SOP-CC-06",
        "title": "Deep-Frozen Biologics & Plasma Excursion ( warmer than -18°C )",
        "category": "Deep-Frozen (-25 to -18°C)",
        "temp_scope": "> -18°C",
        "content": (
            "SOP-CC-06 — Deep-Frozen Plasma & Biologics Excursion: For shipments requiring -25°C to -18°C, any sensor "
            "reading warmer than -15°C requires immediate transfer to Freezer Bay F1 (-25 to -18°C), dry-ice top-up "
            "verification, visual thaw inspection without opening primary sterile bags, and mandatory QA Officer "
            "escalation."
        ),
    },
    {
        "sop_id": "SOP-CC-07",
        "title": "Perishable Dairy & Probiotic Culture Excursion (>6°C)",
        "category": "Perishables / Dairy",
        "temp_scope": ">6.0°C (Allowed: 1–6°C)",
        "content": (
            "SOP-CC-07 — Dairy & Probiotic Cold-Chain Excursion: If live probiotic cultures or dairy cargo exceed "
            "6.0°C for >30 minutes, log core product temperature with visual evidence, transfer to a 1–6°C or 2–8°C "
            "chill bay, hold dispatch, and notify Food Safety QA for microbiological lot review."
        ),
    },
    {
        "sop_id": "SOP-CC-08",
        "title": "QA Disposition Governance & 21 CFR Part 11 / CDSCO Audit Trail",
        "category": "Regulatory Compliance",
        "temp_scope": "All Pharmaceutical Lots",
        "content": (
            "SOP-CC-08 — Regulatory Audit Trail & Human-in-the-Loop QA Disposition: Every pharmaceutical cold-chain "
            "exception record must retain an immutable UTC timestamp, SHA-256 hashed visual evidence, cited SOP ID, "
            "and voice confirmation record. Automated assistants may log facts, reserve quarantine storage, and alert "
            "QA, but batch release, quarantine approval, or rejection decisions belong strictly to a licensed QA Officer."
        ),
    },
]


def ensure_seeded(db: ColdChainDatabase | None = None, force_reset_logs: bool = False) -> dict[str, Any]:
    """
    Idempotently initializes tables and seeds all shipments, cold bays, and 8 embedded SOPs.
    Automatically upgrades SOP vectors to `gemini-embedding-2` if GEMINI_API_KEY was added after
    an initial offline seed.
    """
    target_db = db or get_db()
    target_db.init_schema()
    settings = get_settings()

    existing_count, existing_models = target_db.count_sops_and_models()
    needs_live_reembed = bool(settings.gemini_api_key) and ("deterministic-local-768" in existing_models)

    if existing_count == len(SEED_SOPS) and not needs_live_reembed:
        if force_reset_logs:
            target_db.upsert_seed_data(
                shipments=SEED_SHIPMENTS,
                cold_bays=SEED_COLD_BAYS,
                sops_with_embeddings=[],
                reset_operational_logs=True,
            )
        return {
            "seeded": False,
            "db_backend": target_db.backend_mode,
            "sop_count": existing_count,
            "embedding_models": sorted(existing_models),
        }

    sop_texts = [
        f"{item['sop_id']} | {item['title']} | {item['category']} | {item['temp_scope']}\n{item['content']}"
        for item in SEED_SOPS
    ]
    vectors, model_used = embed_texts(sop_texts)

    sops_with_embeddings = [
        {
            **sop,
            "embedding": vec,
            "embedding_model": model_used,
        }
        for sop, vec in zip(SEED_SOPS, vectors)
    ]

    target_db.upsert_seed_data(
        shipments=SEED_SHIPMENTS,
        cold_bays=SEED_COLD_BAYS,
        sops_with_embeddings=sops_with_embeddings,
        reset_operational_logs=force_reset_logs,
    )
    logger.info(
        "Seeded ColdChain Sathi (%s): %d shipments, %d cold bays, %d SOPs embedded via %s",
        target_db.backend_mode,
        len(SEED_SHIPMENTS),
        len(SEED_COLD_BAYS),
        len(SEED_SOPS),
        model_used,
    )
    return {
        "seeded": True,
        "db_backend": target_db.backend_mode,
        "sop_count": len(SEED_SOPS),
        "embedding_model": model_used,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    summary = ensure_seeded(force_reset_logs=True)
    print("Seed complete:", summary)
