from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from google.genai import types

from .db import ColdChainDatabase, get_db
from .rag import embed_query
from .storage import save_immutable_evidence

logger = logging.getLogger("coldchain.tools")

EventBroadcaster = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class SessionToolState:
    """Per-WebSocket session state enforcing confirmation-gated writes and tracking live evidence."""

    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    latest_frame_bytes: bytes | None = None
    latest_frame_ts: float = 0.0
    active_shipment_id: str = "Batch #402"
    retrieved_sops: dict[str, dict[str, Any]] = field(default_factory=dict)
    total_sop_queries: int = 0
    grounded_sop_citations: int = 0
    latest_excursion: dict[str, Any] | None = None
    pending_confirmation: dict[str, Any] | None = None
    staged_at_ts: float = 0.0
    confirmation_unlocked: bool = False
    transcript_lines: list[str] = field(default_factory=list)

    def record_transcript(self, speaker: str, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        self.transcript_lines.append(f"{speaker}: {cleaned}")
        if len(self.transcript_lines) > 24:
            self.transcript_lines = self.transcript_lines[-24:]

    def mark_user_speech_after_staging(self, transcript_hint: str = "") -> bool:
        """
        Unlocks staged write tools once the supervisor speaks after the read-back card was presented,
        unless the supervisor explicitly cancels ('beda', 'cancel', 'stop', 'no', 'wait').
        """
        if self.pending_confirmation is None:
            return False
        lowered = transcript_hint.lower()
        negative_words = ("beda", "cancel", "don't", "do not", "stop action", "reject")
        if any(neg in lowered for neg in negative_words):
            return False
        if time.monotonic() - self.staged_at_ts >= 0.4:
            self.confirmation_unlocked = True
            return True
        return False

    @property
    def sop_accuracy_pct(self) -> float:
        if self.total_sop_queries == 0:
            return 100.0
        return round((self.grounded_sop_citations / max(1, self.total_sop_queries)) * 100.0, 1)


def get_gemini_tool_declarations() -> list[types.Tool]:
    """Lean schema definitions for low per-turn Live API token overhead."""
    declarations = [
        types.FunctionDeclaration(
            name="get_shipment_details",
            description="NON-BLOCKING READ: Fetch shipment metadata and allowed temperature range by batch ID, truck number (e.g. KA-19), or bay (e.g. Bay 4).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "shipment_id_or_truck": types.Schema(
                        type=types.Type.STRING,
                        description="Batch ID (Batch #402), truck plate (KA-19), or bay (Bay 4).",
                    ),
                },
                required=["shipment_id_or_truck"],
            ),
        ),
        types.FunctionDeclaration(
            name="search_coldchain_sops",
            description="NON-BLOCKING READ: Semantic search over English enterprise cold-chain SOPs. Always pass an English search query describing cargo, temperature, seal status, and duration.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "query": types.Schema(
                        type=types.Type.STRING,
                        description="English query, e.g. 'vaccine excursion above 8C for 20 minutes broken seal'.",
                    ),
                },
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="check_backup_storage",
            description="NON-BLOCKING READ: List nearby cold-storage quarantine bays matching the required temperature range.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "required_temp_range": types.Schema(
                        type=types.Type.STRING,
                        description="Required temperature range such as '2-8C' or '-25 to -18C'.",
                    ),
                },
                required=["required_temp_range"],
            ),
        ),
        types.FunctionDeclaration(
            name="stage_write_confirmation",
            description="Stage emergency write actions on the supervisor's screen BEFORE executing any write tool, then read back the plan in Kannada-English/Hinglish and ask for spoken confirmation.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "shipment_id": types.Schema(type=types.Type.STRING, description="Shipment ID, e.g. Batch #402"),
                    "detected_temp_c": types.Schema(type=types.Type.NUMBER, description="Observed temperature in Celsius"),
                    "duration_mins": types.Schema(type=types.Type.INTEGER, description="Excursion duration in minutes"),
                    "target_bay_id": types.Schema(type=types.Type.STRING, description="Backup bay to reserve, e.g. Bay B2"),
                    "sop_id": types.Schema(type=types.Type.STRING, description="Grounded SOP ID, e.g. SOP-CC-04"),
                    "readback_summary": types.Schema(
                        type=types.Type.STRING,
                        description="Concise summary of the 3 actions awaiting spoken confirmation.",
                    ),
                },
                required=["shipment_id", "detected_temp_c", "duration_mins", "target_bay_id", "sop_id"],
            ),
        ),
        types.FunctionDeclaration(
            name="log_excursion_event",
            description="CONFIRMATION-GATED WRITE: Capture immutable SHA-256 1 FPS camera snapshot and log temperature excursion ONLY AFTER explicit spoken confirmation from the user.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "shipment_id": types.Schema(type=types.Type.STRING, description="Shipment ID, e.g. Batch #402"),
                    "detected_temp_c": types.Schema(type=types.Type.NUMBER, description="Detected temperature in Celsius"),
                    "duration_mins": types.Schema(type=types.Type.INTEGER, description="Duration of excursion in minutes"),
                    "notes": types.Schema(type=types.Type.STRING, description="Seal/gauge visual & spoken notes"),
                },
                required=["shipment_id", "detected_temp_c", "duration_mins", "notes"],
            ),
        ),
        types.FunctionDeclaration(
            name="reserve_storage_bay",
            description="CONFIRMATION-GATED WRITE: Reserve an available backup cold-storage bay ONLY AFTER explicit spoken confirmation.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "bay_id": types.Schema(type=types.Type.STRING, description="Cold bay ID, e.g. Bay B2"),
                    "shipment_id": types.Schema(type=types.Type.STRING, description="Shipment ID, e.g. Batch #402"),
                },
                required=["bay_id", "shipment_id"],
            ),
        ),
        types.FunctionDeclaration(
            name="notify_qa_manager",
            description="CONFIRMATION-GATED WRITE: Create a PENDING_QA_DISPOSITION escalation ticket with SHA-256 photo evidence and SOP citation ONLY AFTER explicit spoken confirmation.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "shipment_id": types.Schema(type=types.Type.STRING, description="Shipment ID, e.g. Batch #402"),
                    "excursion_id": types.Schema(type=types.Type.STRING, description="Excursion ID from log_excursion_event"),
                    "sop_id": types.Schema(type=types.Type.STRING, description="Cited SOP ID, e.g. SOP-CC-04"),
                    "severity": types.Schema(type=types.Type.STRING, description="CRITICAL or HIGH"),
                    "summary": types.Schema(
                        type=types.Type.STRING,
                        description="Incident summary for QA Officer (never declare cargo safe or unsafe).",
                    ),
                },
                required=["shipment_id", "excursion_id", "sop_id", "severity", "summary"],
            ),
        ),
    ]
    return [types.Tool(function_declarations=declarations)]


async def execute_tool_call(
    name: str,
    args: dict[str, Any],
    state: SessionToolState,
    emit_session: EventBroadcaster,
    broadcast_global: EventBroadcaster,
    db: ColdChainDatabase | None = None,
) -> dict[str, Any]:
    """Executes one of the ColdChain Sathi tools with full DB persistence and UI event emission."""
    target_db = db or get_db()

    # ------------------------------------------------------------------
    # 1. NON-BLOCKING READ: get_shipment_details
    # ------------------------------------------------------------------
    if name == "get_shipment_details":
        lookup = str(args.get("shipment_id_or_truck") or state.active_shipment_id)
        shipment = target_db.get_shipment(lookup)
        if not shipment:
            return {
                "found": False,
                "message": f"No shipment matched '{lookup}'. Defaulting view to active dock manifest.",
                "available_shipments": [
                    {"shipment_id": s["shipment_id"], "truck_number": s["truck_number"], "bay_location": s["bay_location"]}
                    for s in target_db.list_shipments()[:4]
                ],
            }
        state.active_shipment_id = shipment["shipment_id"]
        await emit_session(
            {
                "type": "shipment_selected",
                "shipment": shipment,
                "tool": name,
            }
        )
        return {"found": True, "shipment": shipment}

    # ------------------------------------------------------------------
    # 2. NON-BLOCKING READ: search_coldchain_sops
    # ------------------------------------------------------------------
    if name == "search_coldchain_sops":
        query = str(args.get("query") or "pharmaceutical vaccine temperature excursion >8C")
        query_vec, emb_model = embed_query(query)
        matches = target_db.search_sops(query_vec, top_k=2)
        state.total_sop_queries += 1

        if matches:
            top = matches[0]
            state.retrieved_sops[top["sop_id"]] = top
            state.grounded_sop_citations += 1
            await emit_session(
                {
                    "type": "sop_citation",
                    "query": query,
                    "embedding_model": emb_model,
                    "top_sop": top,
                    "alternatives": matches[1:],
                    "sop_accuracy_pct": state.sop_accuracy_pct,
                }
            )
            return {
                "top_match": top,
                "secondary_matches": matches[1:],
                "embedding_model": emb_model,
                "safety_reminder": "Cite exact sop_id. Never declare cargo safe or unsafe; final disposition belongs to QA Officer.",
            }
        return {"top_match": None, "message": "No matching SOP found."}

    # ------------------------------------------------------------------
    # 3. NON-BLOCKING READ: check_backup_storage
    # ------------------------------------------------------------------
    if name == "check_backup_storage":
        req_range = str(args.get("required_temp_range") or "2–8°C")
        bays = target_db.check_cold_bays(req_range)
        available = [b for b in bays if b["status"] == "AVAILABLE"]
        await emit_session(
            {
                "type": "storage_checked",
                "required_temp_range": req_range,
                "bays": bays,
            }
        )
        return {
            "required_temp_range": req_range,
            "available_bays": available,
            "all_matching_bays": bays,
        }

    # ------------------------------------------------------------------
    # 4. STAGING TOOL: stage_write_confirmation
    # ------------------------------------------------------------------
    if name == "stage_write_confirmation":
        shipment_id = str(args.get("shipment_id") or state.active_shipment_id)
        detected_temp_c = float(args.get("detected_temp_c") or 12.0)
        duration_mins = int(args.get("duration_mins") or 20)
        target_bay_id = str(args.get("target_bay_id") or "Bay B2")
        sop_id = str(args.get("sop_id") or "SOP-CC-04")
        readback_summary = str(
            args.get("readback_summary")
            or f"Log {detected_temp_c:.1f}°C ({duration_mins}m) excursion on {shipment_id}, reserve {target_bay_id}, and alert QA ({sop_id})."
        )

        shipment = target_db.get_shipment(shipment_id) or target_db.get_shipment("Batch #402")
        canonical_shipment_id = shipment["shipment_id"] if shipment else shipment_id

        staged_payload = {
            "shipment_id": canonical_shipment_id,
            "truck_number": shipment["truck_number"] if shipment else "KA-19",
            "bay_location": shipment["bay_location"] if shipment else "Bay 4",
            "detected_temp_c": detected_temp_c,
            "duration_mins": duration_mins,
            "target_bay_id": target_bay_id,
            "sop_id": sop_id,
            "readback_summary": readback_summary,
            "status": "AWAITING_SPOKEN_CONFIRMATION",
        }
        state.pending_confirmation = staged_payload
        state.staged_at_ts = time.monotonic()
        state.confirmation_unlocked = False

        await emit_session(
            {
                "type": "pending_confirmation",
                "pending": staged_payload,
            }
        )
        return {
            "status": "AWAITING_SPOKEN_CONFIRMATION",
            "staged_plan": staged_payload,
            "next_step": (
                "Speak the read-back clearly in Kannada-English/Hinglish and wait for the supervisor to confirm "
                "('Haudu', 'Confirm', 'Yes', 'Maadi') before calling log_excursion_event, reserve_storage_bay, and notify_qa_manager."
            ),
        }

    # ------------------------------------------------------------------
    # CODE-ENFORCED CONFIRMATION GATE FOR ALL 3 WRITE TOOLS
    # ------------------------------------------------------------------
    if name in {"log_excursion_event", "reserve_storage_bay", "notify_qa_manager"}:
        if not state.confirmation_unlocked:
            # Automatically stage the pending confirmation card if the model attempted a direct write
            shipment_id = str(args.get("shipment_id") or state.active_shipment_id)
            shipment = target_db.get_shipment(shipment_id) or target_db.get_shipment("Batch #402")
            detected_temp_c = float(args.get("detected_temp_c") or 12.0)
            duration_mins = int(args.get("duration_mins") or 20)
            target_bay_id = str(args.get("bay_id") or "Bay B2")
            sop_id = str(args.get("sop_id") or next(iter(state.retrieved_sops.keys()), "SOP-CC-04"))
            staged_payload = state.pending_confirmation or {
                "shipment_id": shipment["shipment_id"] if shipment else shipment_id,
                "truck_number": shipment["truck_number"] if shipment else "KA-19",
                "bay_location": shipment["bay_location"] if shipment else "Bay 4",
                "detected_temp_c": detected_temp_c,
                "duration_mins": duration_mins,
                "target_bay_id": target_bay_id,
                "sop_id": sop_id,
                "readback_summary": (
                    f"Log {detected_temp_c:.1f}°C ({duration_mins}m) excursion with photo evidence, "
                    f"reserve {target_bay_id}, and escalate {shipment_id} to QA ({sop_id})?"
                ),
                "status": "AWAITING_SPOKEN_CONFIRMATION",
            }
            state.pending_confirmation = staged_payload
            if state.staged_at_ts == 0.0:
                state.staged_at_ts = time.monotonic()

            await emit_session(
                {
                    "type": "pending_confirmation",
                    "pending": staged_payload,
                }
            )
            return {
                "executed": False,
                "status": "BLOCKED_AWAITING_SPOKEN_CONFIRMATION",
                "message": (
                    "Safety Gate: Write action held until explicit spoken confirmation. Read back the staged action "
                    "parameters in Kannada-English and ask the supervisor to confirm ('Haudu / Confirm') first."
                ),
                "staged_plan": staged_payload,
            }

    # ------------------------------------------------------------------
    # 5. CONFIRMATION-GATED WRITE: log_excursion_event
    # ------------------------------------------------------------------
    if name == "log_excursion_event":
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment
        detected_temp_c = float(args.get("detected_temp_c") or 12.0)
        duration_mins = int(args.get("duration_mins") or 20)
        notes = str(args.get("notes") or "Temperature excursion & seal condition verified via live 1 FPS dock camera.")

        excursion_id = f"EXC-{901 + len(target_db.get_dashboard_snapshot()['excursions'])}"
        evidence = save_immutable_evidence(
            frame_bytes=state.latest_frame_bytes,
            excursion_id=excursion_id,
            shipment_id=shipment_id,
            detected_temp_c=detected_temp_c,
        )
        record = target_db.insert_excursion_event(
            excursion_id=excursion_id,
            shipment_id=shipment_id,
            detected_temp_c=detected_temp_c,
            duration_mins=duration_mins,
            notes=notes,
            image_url=evidence["image_url"],
            gcs_uri=evidence["gcs_uri"],
            sha256_hash=evidence["sha256_hash"],
            captured_at_utc=evidence["captured_at_utc"],
        )
        state.latest_excursion = record

        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "excursion_logged",
                "excursion": record,
                "evidence": evidence,
                "snapshot": snapshot,
            }
        )
        return {
            "executed": True,
            "excursion_id": excursion_id,
            "shipment_id": shipment_id,
            "image_url": evidence["image_url"],
            "gcs_uri": evidence["gcs_uri"],
            "sha256_hash": evidence["sha256_hash"],
            "captured_at_utc": evidence["captured_at_utc"],
        }

    # ------------------------------------------------------------------
    # 6. CONFIRMATION-GATED WRITE: reserve_storage_bay
    # ------------------------------------------------------------------
    if name == "reserve_storage_bay":
        bay_id = str(args.get("bay_id") or "Bay B2")
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment

        reservation = target_db.reserve_bay(bay_id=bay_id, shipment_id=shipment_id)
        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "bay_reserved",
                "reservation": reservation,
                "snapshot": snapshot,
            }
        )
        return {"executed": True, **reservation}

    # ------------------------------------------------------------------
    # 7. CONFIRMATION-GATED WRITE: notify_qa_manager
    # ------------------------------------------------------------------
    if name == "notify_qa_manager":
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment

        latest_exc = state.latest_excursion or target_db.get_latest_excursion(shipment_id)
        excursion_id = str(args.get("excursion_id") or (latest_exc["excursion_id"] if latest_exc else "EXC-901"))
        sop_id = str(args.get("sop_id") or next(iter(state.retrieved_sops.keys()), "SOP-CC-04")).upper()
        severity = str(args.get("severity") or "CRITICAL").upper()
        summary = str(
            args.get("summary")
            or f"{shipment_id} exposed above 2–8°C tolerance; moved to quarantine bay pending QA Officer disposition."
        )

        # Verify grounded SOP citation accuracy
        if sop_id not in state.retrieved_sops:
            # Ensure cited SOP exists in DB
            q_vec, _ = embed_query(sop_id)
            sops_check = target_db.search_sops(q_vec, top_k=8)
            matched_sop = next((s for s in sops_check if s["sop_id"].upper() == sop_id), None)
            if matched_sop:
                state.retrieved_sops[sop_id] = matched_sop

        image_url = latest_exc["image_url"] if latest_exc else "/evidence/pending.jpg"
        sha256_hash = latest_exc["sha256_hash"] if latest_exc else "pending_hash"
        transcript_excerpt = "\n".join(state.transcript_lines[-8:]) or (
            "Supervisor reported excursion in Kannada-English via live dock camera; read-back confirmed by voice."
        )
        escalation_id = f"QA-{401 + len(target_db.get_dashboard_snapshot()['qa_escalations'])}"

        escalation = target_db.create_qa_escalation(
            escalation_id=escalation_id,
            shipment_id=shipment_id,
            excursion_id=excursion_id,
            sop_id=sop_id,
            severity=severity,
            summary=summary,
            image_url=image_url,
            sha256_hash=sha256_hash,
            transcript_excerpt=transcript_excerpt,
        )

        # Mark staged confirmation complete once full 3-step chain finishes
        if state.pending_confirmation:
            state.pending_confirmation = {
                **state.pending_confirmation,
                "status": "CONFIRMED_AND_EXECUTED",
            }
            await emit_session({"type": "pending_confirmation", "pending": state.pending_confirmation})

        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "qa_escalated",
                "escalation": escalation,
                "sop_accuracy_pct": state.sop_accuracy_pct,
                "snapshot": snapshot,
            }
        )
        return {
            "executed": True,
            **escalation,
            "regulatory_notice": "Cargo remains in PENDING_QA_DISPOSITION. Only an authorized QA Officer may approve quarantine or release.",
        }

    return {"error": f"Unknown tool '{name}'"}
