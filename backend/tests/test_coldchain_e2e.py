from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.db import get_db
from backend.main import app
from backend.seed import ensure_seeded
from backend.storage import generate_fallback_gauge_jpeg
from backend.tools import SessionToolState, execute_tool_call


def test_end_to_end_tools_and_confirmation_gate() -> None:
    ensure_seeded(force_reset_logs=True)
    db = get_db()
    state = SessionToolState()
    emitted: list[dict] = []

    async def noop_emit(ev: dict) -> None:
        emitted.append(ev)

    async def run_flow() -> None:
        # 1. Non-blocking read: get_shipment_details("KA-19") -> Batch #402
        ship = await execute_tool_call("get_shipment_details", {"shipment_id_or_truck": "KA-19"}, state, noop_emit, noop_emit, db)
        assert ship["found"] is True
        assert ship["shipment"]["shipment_id"] == "Batch #402"
        assert ship["shipment"]["allowed_range"] == "2–8°C"

        # 1b. Unknown trucks (including overlapping digits like DL-01 or RJ-19 or KA-99) must NOT false-match!
        for unknown_plate in ("KA-99", "DL-01", "RJ-19", "Batch #999"):
            unk = await execute_tool_call("get_shipment_details", {"shipment_id_or_truck": unknown_plate}, state, noop_emit, noop_emit, db)
            assert unk["found"] is False, f"Expected {unknown_plate} to not match, got {unk}"

        # 2. Non-blocking read: search_coldchain_sops -> must retrieve SOP-CC-04
        sop = await execute_tool_call(
            "search_coldchain_sops",
            {"query": "Pharmaceutical vaccine excursion 12C above 8C for 20 minutes broken seal"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert sop["top_match"] is not None
        assert sop["top_match"]["sop_id"] == "SOP-CC-04"

        # 3. Non-blocking read: check_backup_storage -> Bay B2 must be AVAILABLE
        bays = await execute_tool_call("check_backup_storage", {"required_temp_range": "2–8°C"}, state, noop_emit, noop_emit, db)
        avail_ids = [b["bay_id"] for b in bays["available_bays"]]
        assert "Bay B2" in avail_ids

        # 4. Write gate test: calling log_excursion_event WITHOUT confirmation MUST be blocked!
        sample_frame = generate_fallback_gauge_jpeg("Batch #402", 12.0, "Bay 4 | KA-19")
        expected_sha256 = hashlib.sha256(sample_frame).hexdigest()
        state.latest_frame_bytes = sample_frame

        blocked = await execute_tool_call(
            "log_excursion_event",
            {"shipment_id": "Batch #402", "detected_temp_c": 12.0, "duration_mins": 20, "notes": "12C display"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert blocked["executed"] is False
        assert blocked["status"] == "BLOCKED_AWAITING_SPOKEN_CONFIRMATION"
        assert state.pending_confirmation is not None

        # 5. Simulate spoken confirmation after staging window
        state.staged_at_ts = time.monotonic() - 1.0
        unlocked = state.mark_user_speech_after_staging("Haudu confirm maadi")
        assert unlocked is True

        # 6. Execute all 3 confirmation-gated write tools
        exc = await execute_tool_call(
            "log_excursion_event",
            {"shipment_id": "Batch #402", "detected_temp_c": 12.0, "duration_mins": 20, "notes": "12C display + broken seal"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert exc["executed"] is True
        assert exc["sha256_hash"] == expected_sha256
        saved_file = get_settings().evidence_dir / Path(exc["image_url"]).name
        assert saved_file.exists()

        res_bay = await execute_tool_call(
            "reserve_storage_bay",
            {"bay_id": "Bay B2", "shipment_id": "Batch #402"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert res_bay["executed"] is True
        assert res_bay["status"] == "RESERVED"

        qa = await execute_tool_call(
            "notify_qa_manager",
            {
                "shipment_id": "Batch #402",
                "excursion_id": exc["excursion_id"],
                "sop_id": "SOP-CC-04",
                "severity": "CRITICAL",
                "summary": "Batch #402 exposed to 12C for 20 mins; Bay B2 reserved.",
            },
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert qa["executed"] is True
        assert qa["status"] == "PENDING_QA_DISPOSITION"

        # 7. Duplicate confirmation / write idempotency check (must NOT create EXC-902 or QA-402!)
        exc_dup = await execute_tool_call(
            "log_excursion_event",
            {"shipment_id": "Batch #402", "detected_temp_c": 12.0, "duration_mins": 20, "notes": "12C display + broken seal"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert exc_dup.get("idempotent_replay") is True
        assert exc_dup["excursion_id"] == exc["excursion_id"]
        assert len(db.get_dashboard_snapshot()["excursions"]) == 1

        bay_dup = await execute_tool_call(
            "reserve_storage_bay",
            {"bay_id": "Bay B2", "shipment_id": "Batch #402"},
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert bay_dup.get("idempotent_replay") is True

        qa_dup = await execute_tool_call(
            "notify_qa_manager",
            {
                "shipment_id": "Batch #402",
                "excursion_id": exc["excursion_id"],
                "sop_id": "SOP-CC-04",
                "severity": "CRITICAL",
                "summary": "Batch #402 exposed to 12C for 20 mins; Bay B2 reserved.",
            },
            state,
            noop_emit,
            noop_emit,
            db,
        )
        assert qa_dup.get("idempotent_replay") is True
        assert len(db.get_dashboard_snapshot()["qa_escalations"]) == 1

    asyncio.run(run_flow())


def test_rest_and_websocket_endpoints() -> None:
    with TestClient(app) as client:
        # Reset demo state
        r_reset = client.post("/api/reset-demo")
        assert r_reset.status_code == 200

        # Health & State
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # Step 1: Detect & Stage -> then test Cancel -> then Re-Stage
        r_stage = client.post("/api/demo-walkthrough", json={"step": "detect_and_stage", "detected_temp_c": 12.0, "duration_mins": 20})
        assert r_stage.status_code == 200
        assert r_stage.json()["sop"]["top_match"]["sop_id"] == "SOP-CC-04"

        r_cancel = client.post("/api/cancel-confirmation")
        assert r_cancel.status_code == 200
        assert r_cancel.json()["pending"]["status"] == "CANCELLED"

        r_restage = client.post("/api/demo-walkthrough", json={"step": "detect_and_stage", "detected_temp_c": 12.0, "duration_mins": 20})
        assert r_restage.status_code == 200

        # Step 2: Confirm & Execute
        r_exec = client.post("/api/demo-walkthrough", json={"step": "confirm_and_execute", "detected_temp_c": 12.0, "duration_mins": 20})
        assert r_exec.status_code == 200
        esc_id = r_exec.json()["qa_escalation"]["escalation_id"]

        # Step 3: QA Officer Human-in-the-Loop Disposition & Incident Timeline Verification
        r_qa = client.post(f"/api/qa/{esc_id}/decision", json={"decision": "QUARANTINE_APPROVED"})
        assert r_qa.status_code == 200
        assert r_qa.json()["updated_escalation"]["status"] == "QUARANTINE_APPROVED"
        assert r_qa.json()["snapshot"]["active_shipment"]["status"] == "QUARANTINED"
        timeline_stages = [ev["stage"] for ev in r_qa.json()["snapshot"]["timeline"]]
        assert "VISION_DETECTED" in timeline_stages
        assert "SOP_RETRIEVED" in timeline_stages
        assert "CONFIRMATION_CANCELLED" in timeline_stages
        assert "CONFIRMED_BY_SUPERVISOR" in timeline_stages
        assert "EXCURSION_LOGGED" in timeline_stages
        assert "BAY_RESERVED" in timeline_stages
        assert "QA_NOTIFIED" in timeline_stages
        assert "QA_DISPOSITION" in timeline_stages

        # Step 4: WebSocket /ws/live initial handshake
        with client.websocket_connect("/ws/live") as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "session_init"
            assert init_msg["snapshot"]["active_shipment"]["shipment_id"] == "Batch #402"

        # Step 5: Verify built React SPA & AudioWorklet served from single-port FastAPI (:8080)
        r_spa = client.get("/")
        assert r_spa.status_code == 200
        assert "ColdChain Sathi" in r_spa.text

        r_worklet = client.get("/audio-processor.js")
        assert r_worklet.status_code == 200
        assert "pcm16-capture-processor" in r_worklet.text

        # Leave database freshly reset for user launch
        client.post("/api/reset-demo")


if __name__ == "__main__":
    test_end_to_end_tools_and_confirmation_gate()
    print("[PASS] test_end_to_end_tools_and_confirmation_gate")
    test_rest_and_websocket_endpoints()
    print("[PASS] test_rest_and_websocket_endpoints")
    print("ALL BACKEND & WEBSOCKET E2E TESTS PASSED!")

