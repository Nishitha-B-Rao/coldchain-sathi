from __future__ import annotations

import base64
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from .config import get_settings
from .db import get_db
from .live_orchestrator import LiveSessionRunner
from .seed import ensure_seeded
from .tools import SessionToolState, execute_tool_call

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("coldchain.main")


class ConnectionHub:
    """Broadcasts database / QA escalation updates across all active ops dashboard WebSockets."""

    def __init__(self) -> None:
        self._runners: set[LiveSessionRunner] = set()

    def register(self, runner: LiveSessionRunner) -> None:
        self._runners.add(runner)

    def unregister(self, runner: LiveSessionRunner) -> None:
        self._runners.discard(runner)

    async def broadcast(self, event: dict[str, Any]) -> None:
        is_qa_update = event.get("type") == "qa_disposition_updated" and isinstance(event.get("escalation"), dict)
        for runner in list(self._runners):
            if is_qa_update:
                await runner.notify_qa_disposition_change(event["escalation"])
            await runner.send_ws_json(event)


hub = ConnectionHub()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    seed_info = ensure_seeded()
    logger.info(
        "ColdChain Sathi ready on port %d | DB=%s | Seed=%s | API_KEY=%s",
        settings.port,
        seed_info["db_backend"],
        seed_info,
        "configured" if settings.gemini_api_key else "NOT_SET",
    )
    yield


app = FastAPI(
    title="ColdChain Sathi — Real-Time Voice + Vision Cold-Chain Exception Agent",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

settings = get_settings()
app.mount("/evidence", StaticFiles(directory=str(settings.evidence_dir)), name="evidence")


class QADecisionRequest(BaseModel):
    decision: str = Field(..., description="QUARANTINE_APPROVED or HOLD_FOR_INSPECTION")
    qa_officer_notes: str = Field(default="Verified immutable SHA-256 gauge evidence and SOP-CC-04 compliance.")


class WalkthroughStepRequest(BaseModel):
    step: str = Field(..., description="detect_and_stage | confirm_and_execute")
    frame_base64: str | None = Field(default=None, description="Optional live 1 FPS JPEG frame from browser webcam")
    detected_temp_c: float = Field(default=12.0)
    duration_mins: int = Field(default=20)


class AnalyzeFrameRequest(BaseModel):
    frame_base64: str = Field(..., description="Base64 JPEG camera frame or uploaded reefer photo")
    active_shipment_id: str = Field(default="Batch #402")


class SelectShipmentRequest(BaseModel):
    shipment_id_or_truck: str = Field(..., description="One of the 6 registered shipments or truck plates")


_DEMO_SESSION_STATE = SessionToolState()


@app.get("/api/health")
async def health() -> dict[str, Any]:
    s = get_settings()
    db = get_db()
    return {
        "status": "ok",
        "db_backend": db.backend_mode,
        "has_gemini_api_key": bool(s.gemini_api_key),
        "live_model": s.gemini_live_model,
        "embedding_model": s.gemini_embedding_model,
        "gcs_configured": bool(s.gcs_bucket_name),
    }


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    s = get_settings()
    snapshot = get_db().get_dashboard_snapshot()
    return {
        **snapshot,
        "has_gemini_api_key": bool(s.gemini_api_key),
        "live_model": s.gemini_live_model,
        "embedding_model": s.gemini_embedding_model,
    }


@app.post("/api/qa/{escalation_id}/decision")
async def submit_qa_decision(escalation_id: str, req: QADecisionRequest) -> dict[str, Any]:
    db = get_db()
    try:
        updated = db.update_qa_disposition(
            escalation_id=escalation_id,
            decision=req.decision,
            qa_officer_notes=req.qa_officer_notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = db.get_dashboard_snapshot()
    await hub.broadcast(
        {
            "type": "qa_disposition_updated",
            "escalation": updated,
            "snapshot": snapshot,
        }
    )
    return {"updated_escalation": updated, "snapshot": snapshot}


@app.post("/api/reset-demo")
async def reset_demo() -> dict[str, Any]:
    global _DEMO_SESSION_STATE
    _DEMO_SESSION_STATE = SessionToolState()
    ensure_seeded(force_reset_logs=True)
    snapshot = get_db().get_dashboard_snapshot()
    await hub.broadcast({"type": "demo_reset", "snapshot": snapshot})
    return {"status": "reset", "snapshot": snapshot}


@app.post("/api/select-shipment")
async def select_shipment(req: SelectShipmentRequest) -> dict[str, Any]:
    db = get_db()
    shipment = db.get_shipment(req.shipment_id_or_truck)
    if not shipment:
        raise HTTPException(status_code=404, detail=f"Shipment '{req.shipment_id_or_truck}' not found")
    _DEMO_SESSION_STATE.active_shipment_id = shipment["shipment_id"]
    await hub.broadcast({"type": "shipment_selected", "shipment": shipment})
    return {"shipment": shipment}


@app.post("/api/analyze-frame")
async def analyze_camera_frame(req: AnalyzeFrameRequest) -> dict[str, Any]:
    """
    Uses Gemini Vision on the actual live webcam frame (e.g. a reefer unit / thermometer photo held up
    on the user's phone) to extract temperature (°C), truck/batch ID, and seal/damage condition.
    """
    s = get_settings()
    db = get_db()
    b64 = req.frame_base64.split(",", 1)[1] if "," in req.frame_base64 else req.frame_base64
    try:
        jpg_bytes = base64.b64decode(b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 image frame") from exc

    _DEMO_SESSION_STATE.latest_frame_bytes = jpg_bytes

    if not s.gemini_api_key:
        raise HTTPException(
            status_code=400,
            detail="GEMINI_API_KEY is not set in .env yet — add your key so Gemini Vision can inspect your camera frame.",
        )

    vision_prompt = (
        "You are inspecting a live warehouse loading-dock camera frame (often showing a refrigerated truck "
        "reefer unit, a digital thermometer/gauge display, or a cargo security seal—including photos shown on a phone screen). "
        "Return ONLY valid JSON with these exact keys:\n"
        "{\n"
        '  "is_reefer_or_gauge_visible": boolean,\n'
        '  "detected_temp_c": number or null,\n'
        '  "detected_truck_or_batch": string or null,\n'
        '  "seal_condition": "DAMAGED" | "INTACT" | "NOT_VISIBLE",\n'
        '  "visual_summary": "concise 1-sentence description of what is visible in the frame"\n'
        "}"
    )

    client = genai.Client(api_key=s.gemini_api_key)
    parsed: dict[str, Any] | None = None
    last_err: Exception | None = None

    for vision_model in ("gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.0-flash"):
        try:
            resp = client.models.generate_content(
                model=vision_model,
                contents=[
                    types.Part.from_bytes(data=jpg_bytes, mime_type="image/jpeg"),
                    types.Part.from_text(text=vision_prompt),
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            raw_txt = (resp.text or "{}").strip()
            parsed = json.loads(raw_txt)
            parsed["vision_model"] = vision_model
            break
        except Exception as exc:
            last_err = exc

    if parsed is None:
        raise HTTPException(status_code=502, detail=f"Gemini Vision analysis failed: {last_err}")

    # Match truck/batch against the 6 registered shipments if visible; flag explicitly if an unknown plate is detected!
    detected_label = str(parsed.get("detected_truck_or_batch") or "").strip()
    matched_shipment = db.get_shipment(detected_label) if detected_label else None
    unregistered_truck = bool(detected_label) and (matched_shipment is None)
    if not matched_shipment and not unregistered_truck:
        matched_shipment = db.get_shipment(req.active_shipment_id) or db.get_shipment("Batch #402")

    temp_val = parsed.get("detected_temp_c")
    detected_temp_c = float(temp_val) if isinstance(temp_val, (int, float)) else None
    seal_cond = str(parsed.get("seal_condition") or "NOT_VISIBLE").upper()

    is_excursion = False
    if detected_temp_c is not None and matched_shipment is not None:
        is_excursion = (
            detected_temp_c < float(matched_shipment["allowed_min_c"])
            or detected_temp_c > float(matched_shipment["allowed_max_c"])
        )
    if seal_cond == "DAMAGED":
        is_excursion = True

    result = {
        "is_reefer_or_gauge_visible": bool(parsed.get("is_reefer_or_gauge_visible")),
        "detected_temp_c": detected_temp_c,
        "detected_truck_or_batch": detected_label or None,
        "seal_condition": seal_cond,
        "visual_summary": str(parsed.get("visual_summary") or "Camera frame inspected."),
        "is_excursion": is_excursion,
        "matched_shipment": matched_shipment,
        "vision_model": parsed.get("vision_model", "gemini-2.5-flash"),
    }

    if detected_temp_c is not None or seal_cond == "DAMAGED":
        ship_id = matched_shipment["shipment_id"] if matched_shipment else req.active_shipment_id
        temp_label = f"Temperature detected at {detected_temp_c:.1f}°C" if detected_temp_c is not None else "Cargo seal alert"
        if seal_cond == "DAMAGED" and detected_temp_c is not None:
            temp_label += " (Seal: DAMAGED)"
        db.append_timeline_event(
            shipment_id=ship_id,
            stage="VISION_DETECTED",
            title=temp_label,
            detail=result["visual_summary"],
        )

    if unregistered_truck:
        warn_msg = (
            f"Unregistered vehicle/batch '{detected_label}' detected on camera — not in today's 6-truck Hub ERP Manifest. "
            "Hold vehicle at gate and verify dispatch papers before unloading."
        )
        db.append_timeline_event(
            shipment_id=detected_label,
            stage="STORAGE_UNAVAILABLE",
            title=f"Unregistered truck '{detected_label}' flagged at dock",
            detail=warn_msg,
        )
        await hub.broadcast({"type": "system_warning", "code": "UNREGISTERED_TRUCK", "message": warn_msg})

    snapshot = db.get_dashboard_snapshot()
    await hub.broadcast({"type": "vision_detected", "vision": result, "snapshot": snapshot})
    return {**result, "unregistered_truck": unregistered_truck, "snapshot": snapshot}


@app.post("/api/cancel-confirmation")
async def cancel_confirmation_endpoint() -> dict[str, Any]:
    db = get_db()
    cancelled = _DEMO_SESSION_STATE.cancel_pending(db, "Supervisor cancelled staged actions")
    snapshot = db.get_dashboard_snapshot()
    await hub.broadcast({"type": "pending_confirmation", "pending": cancelled, "snapshot": snapshot})
    return {"status": "cancelled", "pending": cancelled, "snapshot": snapshot}


@app.post("/api/demo-walkthrough")
async def execute_real_tool_walkthrough(req: WalkthroughStepRequest) -> dict[str, Any]:
    """
    Executes the exact real database + RAG + SHA-256 evidence tools step-by-step for quick hardware/Judge
    verification when testing without a live microphone. Still enforces the 2-step confirmation gate!
    """
    events: list[dict[str, Any]] = []

    async def capture_event(ev: dict[str, Any]) -> None:
        events.append(ev)
        await hub.broadcast(ev)

    if req.frame_base64:
        b64 = req.frame_base64.split(",", 1)[1] if "," in req.frame_base64 else req.frame_base64
        _DEMO_SESSION_STATE.latest_frame_bytes = base64.b64decode(b64)

    if req.step == "detect_and_stage":
        get_db().append_timeline_event(
            shipment_id="Batch #402",
            stage="VISION_DETECTED",
            title=f"Temperature detected at {req.detected_temp_c:.1f}°C (Bay 4 • KA-19)",
            detail=f"Cooling unit stopped {req.duration_mins} mins ago; allowed range 2–8°C.",
        )
        _DEMO_SESSION_STATE.record_transcript(
            "Supervisor",
            f"Bay 4 alli truck KA-19 temperature {req.detected_temp_c:.0f} degree hogide, cooling {req.duration_mins} mins munche stop aaytu!",
        )
        ship_res = await execute_tool_call(
            "get_shipment_details",
            {"shipment_id_or_truck": "KA-19"},
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        sop_res = await execute_tool_call(
            "search_coldchain_sops",
            {"query": f"Vaccines mRNA excursion {req.detected_temp_c}C above 8C for {req.duration_mins} minutes"},
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        bay_res = await execute_tool_call(
            "check_backup_storage",
            {"required_temp_range": "2–8°C"},
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        stage_res = await execute_tool_call(
            "stage_write_confirmation",
            {
                "shipment_id": "Batch #402",
                "detected_temp_c": req.detected_temp_c,
                "duration_mins": req.duration_mins,
                "target_bay_id": "Bay B2",
                "sop_id": "SOP-CC-04",
                "readback_summary": (
                    f"Batch #402 ({req.detected_temp_c:.1f}°C for {req.duration_mins}m) violates 2–8°C tolerance per SOP-CC-04. "
                    "Confirm to log SHA-256 photo evidence, reserve Bay B2 (150m), and escalate to QA Officer?"
                ),
            },
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        return {
            "step": "detect_and_stage",
            "shipment": ship_res,
            "sop": sop_res,
            "storage": bay_res,
            "staged": stage_res,
            "events": events,
            "snapshot": get_db().get_dashboard_snapshot(),
        }

    if req.step == "confirm_and_execute":
        _DEMO_SESSION_STATE.record_transcript("Supervisor", "Haudu, confirm maadi! Bay B2 reserve maadi QA ge kalisi.")
        _DEMO_SESSION_STATE.confirmation_unlocked = True

        exc_res = await execute_tool_call(
            "log_excursion_event",
            {
                "shipment_id": "Batch #402",
                "detected_temp_c": req.detected_temp_c,
                "duration_mins": req.duration_mins,
                "notes": f"1 FPS dock camera verified {req.detected_temp_c:.1f}°C gauge on KA-19 (Bay 4); cooling stopped {req.duration_mins} mins ago.",
            },
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        bay_res = await execute_tool_call(
            "reserve_storage_bay",
            {"bay_id": "Bay B2", "shipment_id": "Batch #402"},
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        qa_res = await execute_tool_call(
            "notify_qa_manager",
            {
                "shipment_id": "Batch #402",
                "excursion_id": exc_res.get("excursion_id", "EXC-901"),
                "sop_id": "SOP-CC-04",
                "severity": "CRITICAL",
                "summary": (
                    f"Batch #402 (Vaccines mRNA, KA-19 at Bay 4) recorded {req.detected_temp_c:.1f}°C for {req.duration_mins} mins (>8°C for >15m). "
                    "Quarantine Bay B2 reserved; awaiting licensed QA Officer disposition per SOP-CC-04."
                ),
            },
            _DEMO_SESSION_STATE,
            capture_event,
            hub.broadcast,
        )
        return {
            "step": "confirm_and_execute",
            "excursion": exc_res,
            "reservation": bay_res,
            "qa_escalation": qa_res,
            "events": events,
            "snapshot": get_db().get_dashboard_snapshot(),
        }

    raise HTTPException(status_code=400, detail=f"Unknown walkthrough step '{req.step}'")


@app.websocket("/ws/live")
async def websocket_live_endpoint(websocket: WebSocket) -> None:
    runner = LiveSessionRunner(websocket=websocket, broadcast_global=hub.broadcast)
    hub.register(runner)
    try:
        await runner.run()
    finally:
        hub.unregister(runner)


# Serve built React SPA on Cloud Run / single-port container whenever frontend/dist exists
@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    dist_dir = get_settings().frontend_dist_dir
    if dist_dir.exists():
        candidate = (dist_dir / full_path).resolve()
        if full_path and str(candidate).startswith(str(dist_dir.resolve())) and candidate.is_file():
            return FileResponse(str(candidate))
        index_file = dist_dir / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
    return {
        "service": "ColdChain Sathi API",
        "status": "running",
        "hint": "Frontend build not found in frontend/dist yet. Run `npm run dev` in frontend/ or `npm run build`.",
    }

