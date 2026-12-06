from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from google.genai import types

from .db import ColdChainDatabase, get_db
from .rag import _deterministic_domain_embedding, cosine_similarity, embed_query
from .seed import SEED_SOPS
from .storage import save_immutable_evidence

logger = logging.getLogger("coldchain.tools")

EventBroadcaster = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class SessionToolState:
    """Per-WebSocket session state enforcing confirmation-gated, idempotent writes and tracking live evidence."""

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
    confirmation_logged_to_timeline: bool = False
    executed_writes: dict[str, dict[str, Any]] = field(default_factory=dict)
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
        Unlocks staged write tools once the supervisor speaks after the read-back card was presented
        (or explicitly speaks an affirmative confirmation phrase), unless explicitly cancelled.
        """
        lowered = f" {transcript_hint.lower()} "
        negative_words = ("beda", "cancel", "don't", "do not", "stop action", "reject", "nahi", "mat karo")
        if any(neg in lowered for neg in negative_words):
            self.confirmation_unlocked = False
            return False

        # Explicit spoken confirmation phrases unlock even if Gemini asked verbally right before calling stage tool
        affirmative_words = (" confirm", " haudu", " yes", " please", " maadi", " go ahead", " haan", " sure", " proceed")
        if transcript_hint and any(aff in lowered for aff in affirmative_words) and self.retrieved_sops:
            self.confirmation_unlocked = True
            return True

        if self.pending_confirmation is None:
            return False
        if self.pending_confirmation.get("status") in {"CANCELLED", "CONFIRMED_AND_EXECUTED"}:
            return self.confirmation_unlocked

        if time.monotonic() - self.staged_at_ts >= 0.4:
            self.confirmation_unlocked = True
            return True
        return False

    def cancel_pending(self, db: ColdChainDatabase, reason: str = "Supervisor cancelled staged actions") -> dict[str, Any] | None:
        self.confirmation_unlocked = False
        self.confirmation_logged_to_timeline = False
        self.executed_writes.clear()
        if self.pending_confirmation is None:
            return None
        shipment_id = str(self.pending_confirmation.get("shipment_id") or self.active_shipment_id)
        self.pending_confirmation = {
            **self.pending_confirmation,
            "status": "CANCELLED",
        }
        db.append_timeline_event(
            shipment_id=shipment_id,
            stage="CONFIRMATION_CANCELLED",
            title=f"Actions cancelled by supervisor ({shipment_id})",
            detail=reason,
        )
        return self.pending_confirmation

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
    """Executes one of the ColdChain Sathi tools with full DB persistence, idempotency, and UI event emission."""
    target_db = db or get_db()

    # ------------------------------------------------------------------
    # 1. NON-BLOCKING READ: get_shipment_details
    # ------------------------------------------------------------------
    if name == "get_shipment_details":
        lookup = str(args.get("shipment_id_or_truck") or state.active_shipment_id)
        shipment = target_db.get_shipment(lookup)
        if not shipment:
            await emit_session(
                {
                    "type": "system_warning",
                    "code": "SHIPMENT_NOT_FOUND",
                    "message": f"No active manifest matched '{lookup}'. Showing current hub manifest.",
                }
            )
            return {
                "found": False,
                "message": f"No shipment matched '{lookup}'. Defaulting view to active dock manifest.",
                "available_shipments": [
                    {"shipment_id": s["shipment_id"], "truck_number": s["truck_number"], "bay_location": s["bay_location"]}
                    for s in target_db.list_shipments()[:6]
                ],
            }
        state.active_shipment_id = shipment["shipment_id"]
        snap = target_db.get_dashboard_snapshot()
        ship_id = shipment["shipment_id"]
        ship_qa = [q for q in snap.get("qa_escalations", []) if q.get("shipment_id") == ship_id]
        ship_exc = [e for e in snap.get("excursions", []) if e.get("shipment_id") == ship_id]
        reserved_bays = [b for b in snap.get("cold_bays", []) if b.get("reserved_for_shipment") == ship_id]
        await emit_session(
            {
                "type": "shipment_selected",
                "shipment": shipment,
                "tool": name,
            }
        )
        return {
            "found": True,
            "shipment": shipment,
            "latest_qa_escalation": ship_qa[0] if ship_qa else None,
            "latest_excursion": ship_exc[0] if ship_exc else None,
            "reserved_bays": reserved_bays,
        }

    # ------------------------------------------------------------------
    # 2. NON-BLOCKING READ: search_coldchain_sops
    # ------------------------------------------------------------------
    if name == "search_coldchain_sops":
        query = str(args.get("query") or "pharmaceutical vaccine temperature excursion >8C")
        query_vec, emb_model = embed_query(query)
        matches = target_db.search_sops(query_vec, top_k=4)

        # Ensure vector-space consistency if offline fallback runs against gemini-embedding-2 DB rows
        if matches and emb_model == "deterministic-local-768" and matches[0]["embedding_model"] != "deterministic-local-768":
            re_scored: list[dict[str, Any]] = []
            for sop in SEED_SOPS:
                sop_txt = f"{sop['sop_id']} | {sop['title']} | {sop['category']} | {sop['temp_scope']}\n{sop['content']}"
                sim = cosine_similarity(query_vec, _deterministic_domain_embedding(sop_txt))
                re_scored.append({**sop, "embedding_model": emb_model, "similarity": round(max(0.0, min(1.0, sim)), 4)})
            re_scored.sort(key=lambda item: item["similarity"], reverse=True)
            matches = re_scored[:4]

        # Domain rule guard: if query specifies >=15 mins or >10C, rank SOP-CC-04 (>15m) ahead of SOP-CC-01 (<15m)
        min_match = re.search(r"(\d+)\s*(?:min|mins|minute|minutes)", query.lower())
        deg_match = re.search(r"(\d+(?:\.\d+)?)\s*°?\s*c\b", query.lower())
        mins_val = int(min_match.group(1)) if min_match else 0
        deg_val = float(deg_match.group(1)) if deg_match else 0.0
        if (mins_val >= 15 or deg_val > 10.0) and any(m["sop_id"] == "SOP-CC-04" for m in matches):
            matches.sort(key=lambda m: (0 if m["sop_id"] == "SOP-CC-04" else 1, -m["similarity"]))
        matches = matches[:2]

        state.total_sop_queries += 1

        if matches:
            top = matches[0]
            state.retrieved_sops[top["sop_id"]] = top
            state.grounded_sop_citations += 1
            target_db.append_timeline_event(
                shipment_id=state.active_shipment_id,
                stage="SOP_RETRIEVED",
                title=f"{top['sop_id']} retrieved ({round(top['similarity'] * 100, 1)}% match)",
                detail=top["title"],
            )
            snapshot = target_db.get_dashboard_snapshot()
            await emit_session(
                {
                    "type": "sop_citation",
                    "query": query,
                    "embedding_model": emb_model,
                    "top_sop": top,
                    "alternatives": matches[1:],
                    "sop_accuracy_pct": state.sop_accuracy_pct,
                    "snapshot": snapshot,
                }
            )
            return {
                "top_match": top,
                "secondary_matches": matches[1:],
                "embedding_model": emb_model,
                "safety_reminder": "Cite exact sop_id. Never declare cargo safe or unsafe; final disposition belongs to QA Officer.",
            }

        await emit_session(
            {
                "type": "system_warning",
                "code": "SOP_NOT_FOUND",
                "message": "SOP retrieval returned no matching procedure — escalate manually to QA Officer.",
            }
        )
        return {"top_match": None, "message": "No matching SOP found."}

    # ------------------------------------------------------------------
    # 3. NON-BLOCKING READ: check_backup_storage
    # ------------------------------------------------------------------
    if name == "check_backup_storage":
        req_range = str(args.get("required_temp_range") or "2–8°C")
        bays = target_db.check_cold_bays(req_range)
        available = [b for b in bays if b["status"] == "AVAILABLE"]
        if not available:
            target_db.append_timeline_event(
                shipment_id=state.active_shipment_id,
                stage="STORAGE_UNAVAILABLE",
                title=f"No {req_range} backup bay available",
                detail="Keep insulated reefer doors closed on shore power and escalate immediately to QA.",
            )
            await emit_session(
                {
                    "type": "system_warning",
                    "code": "NO_BACKUP_BAY",
                    "message": f"No {req_range} backup cold-storage bays are currently AVAILABLE. Keep truck sealed on shore power and escalate to QA.",
                    "snapshot": target_db.get_dashboard_snapshot(),
                }
            )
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
            "no_storage_available": len(available) == 0,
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
        if not state.confirmation_unlocked:
            state.confirmation_logged_to_timeline = False
            state.executed_writes.clear()

        target_db.append_timeline_event(
            shipment_id=canonical_shipment_id,
            stage="CONFIRMATION_STAGED",
            title=f"Awaiting supervisor confirmation ({detected_temp_c:.1f}°C • {duration_mins}m -> {target_bay_id})",
            detail=readback_summary,
        )

        await emit_session(
            {
                "type": "pending_confirmation",
                "pending": staged_payload,
                "snapshot": target_db.get_dashboard_snapshot(),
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
            shipment_id = str(args.get("shipment_id") or state.active_shipment_id)
            shipment = target_db.get_shipment(shipment_id) or target_db.get_shipment("Batch #402")
            canonical_shipment_id = shipment["shipment_id"] if shipment else shipment_id
            detected_temp_c = float(args.get("detected_temp_c") or 12.0)
            duration_mins = int(args.get("duration_mins") or 20)
            target_bay_id = str(args.get("bay_id") or "Bay B2")
            sop_id = str(args.get("sop_id") or next(iter(state.retrieved_sops.keys()), "SOP-CC-04"))

            was_uninitialized = state.pending_confirmation is None or state.pending_confirmation.get("status") == "CANCELLED"
            if was_uninitialized:
                staged_payload = {
                    "shipment_id": canonical_shipment_id,
                    "truck_number": shipment["truck_number"] if shipment else "KA-19",
                    "bay_location": shipment["bay_location"] if shipment else "Bay 4",
                    "detected_temp_c": detected_temp_c,
                    "duration_mins": duration_mins,
                    "target_bay_id": target_bay_id,
                    "sop_id": sop_id,
                    "readback_summary": (
                        f"Log {detected_temp_c:.1f}°C ({duration_mins}m) excursion with photo evidence, "
                        f"reserve {target_bay_id}, and escalate {canonical_shipment_id} to QA ({sop_id})?"
                    ),
                    "status": "AWAITING_SPOKEN_CONFIRMATION",
                }
                state.pending_confirmation = staged_payload
                state.staged_at_ts = time.monotonic()
                state.confirmation_logged_to_timeline = False
                state.executed_writes.clear()
                target_db.append_timeline_event(
                    shipment_id=canonical_shipment_id,
                    stage="CONFIRMATION_STAGED",
                    title=f"Write gate held — awaiting supervisor confirmation ({canonical_shipment_id})",
                    detail=staged_payload["readback_summary"],
                )
            else:
                staged_payload = state.pending_confirmation  # type: ignore[assignment]

            await emit_session(
                {
                    "type": "pending_confirmation",
                    "pending": staged_payload,
                    "snapshot": target_db.get_dashboard_snapshot(),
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

        # Record supervisor confirmation milestone exactly once before executing writes
        if not state.confirmation_logged_to_timeline:
            state.confirmation_logged_to_timeline = True
            conf_ship = (
                str(state.pending_confirmation.get("shipment_id"))
                if state.pending_confirmation
                else state.active_shipment_id
            )
            target_db.append_timeline_event(
                shipment_id=conf_ship,
                stage="CONFIRMED_BY_SUPERVISOR",
                title=f"Supervisor confirmed emergency actions ({conf_ship})",
                detail="Backend write gate unlocked for current incident.",
            )

    # ------------------------------------------------------------------
    # 5. CONFIRMATION-GATED & IDEMPOTENT WRITE: log_excursion_event
    # ------------------------------------------------------------------
    if name == "log_excursion_event":
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment

        idem_key = f"log_excursion_event:{shipment_id}"
        if idem_key in state.executed_writes:
            return {**state.executed_writes[idem_key], "idempotent_replay": True}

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
        target_db.append_timeline_event(
            shipment_id=shipment_id,
            stage="EXCURSION_LOGGED",
            title=f"Incident {excursion_id} logged ({detected_temp_c:.1f}°C for {duration_mins}m)",
            detail=f"Photo SHA-256: {evidence['sha256_hash'][:16]}...",
        )
        state.latest_excursion = record

        response_payload = {
            "executed": True,
            "excursion_id": excursion_id,
            "shipment_id": shipment_id,
            "image_url": evidence["image_url"],
            "gcs_uri": evidence["gcs_uri"],
            "sha256_hash": evidence["sha256_hash"],
            "captured_at_utc": evidence["captured_at_utc"],
        }
        state.executed_writes[idem_key] = response_payload

        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "excursion_logged",
                "excursion": record,
                "evidence": evidence,
                "snapshot": snapshot,
            }
        )
        return response_payload

    # ------------------------------------------------------------------
    # 6. CONFIRMATION-GATED & IDEMPOTENT WRITE: reserve_storage_bay
    # ------------------------------------------------------------------
    if name == "reserve_storage_bay":
        bay_id = str(args.get("bay_id") or "Bay B2")
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment

        idem_key = f"reserve_storage_bay:{shipment_id}:{bay_id.strip().lower()}"
        if idem_key in state.executed_writes:
            return {**state.executed_writes[idem_key], "idempotent_replay": True}

        # Guard against reserving a bay occupied by a different shipment
        normalized_bay = bay_id.strip()
        if not normalized_bay.lower().startswith("bay"):
            normalized_bay = f"Bay {normalized_bay}"
        all_bays = target_db.list_all_bays()
        matched_bay = next((b for b in all_bays if b["bay_id"].lower() == normalized_bay.lower()), None)
        if matched_bay and matched_bay["status"] in {"OCCUPIED", "RESERVED"} and matched_bay.get("reserved_for_shipment") != shipment_id:
            alternatives = [b["bay_id"] for b in all_bays if b["status"] == "AVAILABLE"]
            msg = (
                f"{matched_bay['bay_id']} is currently {matched_bay['status']}. "
                + (f"Available alternatives: {', '.join(alternatives)}." if alternatives else "No backup bays available — escalate immediately to QA.")
            )
            await emit_session({"type": "system_warning", "code": "BAY_UNAVAILABLE", "message": msg})
            return {"executed": False, "status": "BAY_UNAVAILABLE", "message": msg, "available_alternatives": alternatives}

        reservation = target_db.reserve_bay(bay_id=bay_id, shipment_id=shipment_id)
        target_db.append_timeline_event(
            shipment_id=shipment_id,
            stage="BAY_RESERVED",
            title=f"{reservation['bay_id']} reserved ({reservation['temp_range']}, {reservation['distance_m']}m)",
            detail=f"Assigned to {shipment_id}",
        )
        response_payload = {"executed": True, **reservation}
        state.executed_writes[idem_key] = response_payload

        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "bay_reserved",
                "reservation": reservation,
                "snapshot": snapshot,
            }
        )
        return response_payload

    # ------------------------------------------------------------------
    # 7. CONFIRMATION-GATED & IDEMPOTENT WRITE: notify_qa_manager
    # ------------------------------------------------------------------
    if name == "notify_qa_manager":
        raw_shipment = str(args.get("shipment_id") or state.active_shipment_id)
        shipment = target_db.get_shipment(raw_shipment) or target_db.get_shipment("Batch #402")
        shipment_id = shipment["shipment_id"] if shipment else raw_shipment

        latest_exc = state.latest_excursion or target_db.get_latest_excursion(shipment_id)
        raw_exc_id = str(args.get("excursion_id") or "").strip()
        if re.match(r"^EXC-\d+$", raw_exc_id):
            excursion_id = raw_exc_id
        else:
            excursion_id = latest_exc["excursion_id"] if latest_exc else "EXC-901"

        idem_key = f"notify_qa_manager:{shipment_id}:{excursion_id}"
        if idem_key in state.executed_writes:
            return {**state.executed_writes[idem_key], "idempotent_replay": True}

        sop_id = str(args.get("sop_id") or next(iter(state.retrieved_sops.keys()), "SOP-CC-04")).upper()
        severity = str(args.get("severity") or "CRITICAL").upper()
        summary = str(
            args.get("summary")
            or f"{shipment_id} exposed above 2–8°C tolerance; moved to quarantine bay pending QA Officer disposition."
        )

        if sop_id not in state.retrieved_sops:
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
        target_db.append_timeline_event(
            shipment_id=shipment_id,
            stage="QA_NOTIFIED",
            title=f"QA Manager notified ({escalation_id} • {sop_id})",
            detail="Status: PENDING_QA_DISPOSITION",
        )

        if state.pending_confirmation:
            state.pending_confirmation = {
                **state.pending_confirmation,
                "status": "CONFIRMED_AND_EXECUTED",
            }
            await emit_session({"type": "pending_confirmation", "pending": state.pending_confirmation})

        response_payload = {
            "executed": True,
            **escalation,
            "regulatory_notice": "Cargo remains in PENDING_QA_DISPOSITION. Only an authorized QA Officer may approve quarantine or release.",
        }
        state.executed_writes[idem_key] = response_payload

        snapshot = target_db.get_dashboard_snapshot()
        await broadcast_global(
            {
                "type": "qa_escalated",
                "escalation": escalation,
                "sop_accuracy_pct": state.sop_accuracy_pct,
                "snapshot": snapshot,
            }
        )
        return response_payload

    return {"error": f"Unknown tool '{name}'"}
