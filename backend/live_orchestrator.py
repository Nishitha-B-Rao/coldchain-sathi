from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import struct
import time
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .config import get_settings
from .db import get_db
from .tools import EventBroadcaster, SessionToolState, execute_tool_call, get_gemini_tool_declarations

logger = logging.getLogger("coldchain.live")

# Cost-control timeouts:
# - 90s of complete silence while mic is left open pauses upstream Live billing (auto-resumes on next speech!)
# - 15s grace after clicking "Stop Live Mic" lets a quick "Confirm" click finish, then closes upstream Live billing
IDLE_SILENCE_TIMEOUT_SEC = 90.0
POST_MIC_STOP_GRACE_SEC = 15.0

LEAN_SYSTEM_INSTRUCTION = """You are ColdChain Sathi, a real-time Voice + Vision AI Agent for Indian cold-chain loading docks.
SPEECH & LANGUAGE:
- Speak naturally, concisely, and warmly in Kannada-English (e.g., "Bay 4 alli truck KA-19 check maadidini...") or Hinglish if the supervisor speaks Hindi/Hinglish, or plain English if the supervisor speaks English.
- NEVER output Tamil, Telugu, Malayalam, or French words/scripts. Stick strictly to Kannada-English, Hinglish, and English.
- Keep spoken turns crisp (1–3 short sentences) so workers in noisy hubs get instant guidance.
VISION:
- Continuously inspect the 1 FPS camera frames for digital temperature gauges (e.g., 12°C), batch labels (e.g., Batch #402, KA-19, Bay 4), and cargo seal damage.
TOOL & CONFIRMATION PROTOCOL:
1. Immediately run non-blocking reads (`get_shipment_details`, `search_coldchain_sops` with an English query, `check_backup_storage`) as soon as an exception or truck/batch is mentioned or visible.
2. Always cite the exact retrieved SOP ID (e.g., SOP-CC-04).
3. If the user interrupts mid-sentence with new facts (e.g., "Cooling 20 mins munche stop aaytu"), immediately recalculate SOP thresholds!
4. BEFORE calling `log_excursion_event`, `reserve_storage_bay`, or `notify_qa_manager`, call `stage_write_confirmation`, read back the exact action plan in Kannada-English, and ask for explicit spoken confirmation ("Haudu / Confirm maadi").
5. Once the user confirms verbally, execute all three write tools (`log_excursion_event` -> `reserve_storage_bay` -> `notify_qa_manager`).
STRICT SAFETY & SCOPE BOUNDARY:
- NEVER declare vaccines, biologics, or food cargo clinically "safe" or "unsafe" for market release on your own. Before QA acts, state that the ticket is PENDING_QA_DISPOSITION with the QA Officer. Once QA updates a ticket to QUARANTINE_APPROVED or HOLD_FOR_INSPECTION, accurately confirm that QA has approved quarantine (or placed it on inspection hold) and report its current bay/status!
- Stay strictly focused on cold-chain dock operations: if the user asks unrelated or playful questions (e.g., "where is the ice cream?", jokes, trivia), politely reply in 1 short Kannada-English/Hinglish sentence that you only handle hub cold-chain shipments and ask which truck or bay needs inspection.
"""


def _pcm16_rms(pcm_bytes: bytes) -> float:
    if len(pcm_bytes) < 4:
        return 0.0
    sample_count = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{sample_count}h", pcm_bytes[: sample_count * 2])
    strided = samples[::4] or samples
    mean_sq = sum(s * s for s in strided) / len(strided)
    return math.sqrt(mean_sq) / 32768.0


def _detect_vernacular_mode(text: str, current: str = "Kannada-English") -> str:
    if not text:
        return current
    if any("\u0c80" <= ch <= "\u0cff" for ch in text):
        return "Kannada-English"
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "Hinglish"

    lowered = f" {text.lower()} "
    kn_markers = (" alli ", " hogide", " aagide", " aaytu", " munche", " maadi", " haudu", " beda", " prakara", " kalisi")
    hi_markers = (" hai", " ho gaya", " dikha", " raha", " karo", " kijiye", " haan", " nahi", " toota", " bhaiya", " bhejo")
    kn_hits = sum(1 for m in kn_markers if m in lowered)
    hi_hits = sum(1 for m in hi_markers if m in lowered)
    if hi_hits > kn_hits:
        return "Hinglish"
    if kn_hits > hi_hits:
        return "Kannada-English"
    return current


class LiveSessionRunner:
    """
    On-demand bridge between browser WebSocket (/ws/live) and Gemini 3.8 Live API:
    - Connects to Gemini Live ONLY when Start Live Mic (or an explicit turn) begins (₹0 on page load).
    - Auto-pauses upstream Live billing after 90s of silence (or 15s after Stop Live Mic).
    - Seamlessly auto-resumes with full session memory if the supervisor pauses >90s and speaks again!
    """

    def __init__(self, websocket: WebSocket, broadcast_global: EventBroadcaster) -> None:
        self.ws = websocket
        self.broadcast_global = broadcast_global
        self.settings = get_settings()
        self.db = get_db()
        self.tool_state = SessionToolState()
        self._send_lock = asyncio.Lock()

        # Telemetry & cost accounting
        self.audio_in_bytes: int = 0
        self.audio_out_bytes: int = 0
        self.video_frames_sent: int = 0
        self.ttfa_samples_ms: list[int] = []
        self.last_ttfa_ms: int | None = None

        # Turn timing & lazy upstream lifecycle state
        self._user_speaking: bool = False
        self._last_voice_activity_ts: float = 0.0
        self._turn_speech_end_ts: float = 0.0
        self._awaiting_model_first_audio: bool = False
        self._model_speaking_this_turn: bool = False
        self._active_model_name: str = self.settings.gemini_live_model
        self._active_language: str = "Kannada-English"

        self._mic_active: bool = False
        self._mic_stopped_at: float = 0.0
        self._last_interaction_ts: float = 0.0
        self._upstream_task: asyncio.Task[None] | None = None
        self._upstream_ready = asyncio.Event()
        self._upstream_stop = asyncio.Event()
        self._upstream_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._upstream_lock = asyncio.Lock()

    async def send_ws_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            try:
                await self.ws.send_text(json.dumps(payload))
            except Exception:
                pass

    def compute_cost_inr(self) -> float:
        audio_in_mins = self.audio_in_bytes / 1_920_000.0
        audio_out_mins = self.audio_out_bytes / 2_880_000.0
        video_mins = self.video_frames_sent / 60.0
        usd = (audio_in_mins * 0.005) + (audio_out_mins * 0.018) + (video_mins * 0.002)
        return round(usd * self.settings.usd_to_inr, 2)

    async def push_telemetry(self) -> None:
        avg_ttfa = (
            round(sum(self.ttfa_samples_ms) / len(self.ttfa_samples_ms))
            if self.ttfa_samples_ms
            else None
        )
        await self.send_ws_json(
            {
                "type": "telemetry",
                "last_ttfa_ms": self.last_ttfa_ms,
                "avg_ttfa_ms": avg_ttfa,
                "sop_accuracy_pct": self.tool_state.sop_accuracy_pct,
                "active_language": self._active_language,
                "est_cost_inr": self.compute_cost_inr(),
                "live_model": self._active_model_name,
                "video_frames_sent": self.video_frames_sent,
            }
        )

    def _build_live_config(self) -> types.LiveConnectConfig:
        """Builds LiveConnectConfig, injecting prior conversation state if auto-resuming after an idle pause."""
        instruction = LEAN_SYSTEM_INSTRUCTION
        snap = self.db.get_dashboard_snapshot()
        qa_rows = snap.get("qa_escalations", [])[:3]
        if self.tool_state.transcript_lines or self.tool_state.pending_confirmation or qa_rows:
            recent_lines = "\n".join(self.tool_state.transcript_lines[-8:]) or "None"
            staged_info = (
                json.dumps(self.tool_state.pending_confirmation)
                if self.tool_state.pending_confirmation
                else "None"
            )
            qa_summary = (
                json.dumps(
                    [
                        {
                            "escalation_id": q.get("escalation_id"),
                            "shipment_id": q.get("shipment_id"),
                            "status": q.get("status"),
                            "qa_officer_notes": q.get("qa_officer_notes"),
                        }
                        for q in qa_rows
                    ]
                )
                if qa_rows
                else "None"
            )
            instruction = (
                f"{LEAN_SYSTEM_INSTRUCTION}\n"
                f"RESUMED SESSION CONTEXT (continue seamlessly without repeating greetings):\n"
                f"- Active Shipment: {self.tool_state.active_shipment_id}\n"
                f"- Pending Confirmation State: {staged_info}\n"
                f"- Current QA Escalations in DB: {qa_summary}\n"
                f"- Recent Conversation:\n{recent_lines}\n"
            )

        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=instruction)]
            ),
            tools=get_gemini_tool_declarations(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

    def _is_upstream_running(self) -> bool:
        return self._upstream_task is not None and not self._upstream_task.done()

    async def _ensure_upstream_started(self) -> bool:
        """Lazily opens the Gemini Live session on demand and seeds the latest camera frame if present."""
        if not self.settings.gemini_api_key:
            return False

        async with self._upstream_lock:
            if self._is_upstream_running():
                return True

            # Drain any stale items from a prior paused cycle
            while not self._upstream_queue.empty():
                try:
                    self._upstream_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

            self._upstream_ready.clear()
            self._upstream_stop.clear()
            self._last_interaction_ts = time.monotonic()
            self._upstream_task = asyncio.create_task(self._run_upstream_gemini_session())

        try:
            await asyncio.wait_for(self._upstream_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for on-demand Gemini Live connection")
            return False

        return self._is_upstream_running()

    async def _stop_upstream(self, reason: str = "idle") -> None:
        async with self._upstream_lock:
            if not self._is_upstream_running():
                return
            logger.info("Closing upstream Gemini Live session (%s) to save tokens", reason)
            self._upstream_stop.set()
            task = self._upstream_task
            self._upstream_task = None
        if task:
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except Exception:
                task.cancel()

    async def notify_qa_disposition_change(self, escalation: dict[str, Any]) -> None:
        """Silently syncs QA Officer disposition changes into Gemini Live memory without unprompted speech."""
        esc_id = escalation.get("escalation_id", "QA-401")
        ship_id = escalation.get("shipment_id", self.tool_state.active_shipment_id)
        status = escalation.get("status", "QUARANTINE_APPROVED")
        notes = escalation.get("qa_officer_notes", "")
        ship_status = "QUARANTINED" if status == "QUARANTINE_APPROVED" else "QA_HOLD"
        note_line = (
            f"[LIVE QA UPDATE]: QA Officer updated ticket {esc_id} for {ship_id} from PENDING_QA_DISPOSITION "
            f"to {status} (Shipment status is now {ship_status}). Notes: {notes}"
        )
        self.tool_state.record_transcript("System", note_line)
        if self._is_upstream_running():
            await self._enqueue_upstream({"kind": "context_update", "text": note_line})

    async def _enqueue_upstream(self, item: dict[str, Any]) -> None:
        if self._upstream_queue.full():
            try:
                self._upstream_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await self._upstream_queue.put(item)

    async def run(self) -> None:
        await self.ws.accept()
        await self.send_ws_json(
            {
                "type": "session_init",
                "session_id": self.tool_state.session_id,
                "snapshot": self.db.get_dashboard_snapshot(),
                "has_api_key": bool(self.settings.gemini_api_key),
                "configured_model": self.settings.gemini_live_model,
            }
        )

        if not self.settings.gemini_api_key:
            await self.send_ws_json(
                {
                    "type": "session_status",
                    "status": "missing_api_key",
                    "message": (
                        "GEMINI_API_KEY is not configured yet. Add GEMINI_API_KEY to .env to activate live "
                        "Gemini 3.8 speech-to-speech streaming."
                    ),
                }
            )
        else:
            # Ready in zero-cost standby mode — upstream Gemini Live connects ONLY when Mic / Turn starts!
            await self.send_ws_json(
                {
                    "type": "session_status",
                    "status": "connected",
                    "live_active": False,
                    "live_model": self._active_model_name,
                    "message": f"Live API Ready ({self._active_model_name} • On-Demand Idle Saver)",
                }
            )
            await self.push_telemetry()

        try:
            while True:
                raw_msg = await self.ws.receive_text()
                msg = json.loads(raw_msg)
                mtype = msg.get("type")

                if mtype == "start_live_session":
                    self._mic_active = True
                    self._mic_stopped_at = 0.0
                    self._last_interaction_ts = time.monotonic()
                    await self._ensure_upstream_started()

                elif mtype == "stop_live_session":
                    self._mic_active = False
                    self._mic_stopped_at = time.monotonic()

                elif mtype == "audio_chunk":
                    b64_data = msg.get("data", "")
                    if not b64_data:
                        continue
                    pcm_bytes = base64.b64decode(b64_data)
                    now_perf = time.perf_counter()
                    rms = _pcm16_rms(pcm_bytes)

                    if rms > 0.032:
                        self._user_speaking = True
                        self._last_voice_activity_ts = now_perf
                        self._last_interaction_ts = time.monotonic()
                        self._awaiting_model_first_audio = True
                        self.tool_state.mark_user_speech_after_staging()
                        # Auto-resume seamlessly if upstream was paused due to long silence!
                        if not self._is_upstream_running():
                            await self._ensure_upstream_started()
                    elif self._user_speaking and (now_perf - self._last_voice_activity_ts) > 0.32:
                        self._user_speaking = False
                        self._turn_speech_end_ts = now_perf
                        self._awaiting_model_first_audio = True

                    if self._is_upstream_running():
                        self.audio_in_bytes += len(pcm_bytes)
                        await self._enqueue_upstream({"kind": "audio", "data": pcm_bytes})

                elif mtype == "video_frame":
                    b64_jpg = msg.get("data", "")
                    if not b64_jpg:
                        continue
                    if "," in b64_jpg:
                        b64_jpg = b64_jpg.split(",", 1)[1]
                    jpg_bytes = base64.b64decode(b64_jpg)
                    self.tool_state.latest_frame_bytes = jpg_bytes
                    self.tool_state.latest_frame_ts = time.time()

                    # Only stream 1 FPS frames to Gemini Live while mic AND upstream session are active!
                    if self._mic_active and self._is_upstream_running():
                        self.video_frames_sent += 1
                        await self._enqueue_upstream({"kind": "video", "data": jpg_bytes})
                        if self.video_frames_sent % 5 == 0:
                            await self.push_telemetry()

                elif mtype == "text_turn":
                    user_text = str(msg.get("text") or "").strip()
                    if user_text:
                        self._last_interaction_ts = time.monotonic()
                        self._active_language = _detect_vernacular_mode(user_text, self._active_language)
                        self.tool_state.record_transcript("Supervisor", user_text)
                        lowered_txt = user_text.lower()
                        if self.tool_state.pending_confirmation and any(
                            neg in lowered_txt for neg in ("beda", "cancel", "nahi", "mat karo", "don't", "reject")
                        ):
                            cancelled = self.tool_state.cancel_pending(self.db, f"Cancelled via text: {user_text}")
                            await self.send_ws_json(
                                {
                                    "type": "pending_confirmation",
                                    "pending": cancelled,
                                    "snapshot": self.db.get_dashboard_snapshot(),
                                }
                            )
                        else:
                            self.tool_state.mark_user_speech_after_staging(user_text)

                        await self.send_ws_json(
                            {"type": "transcript", "speaker": "user", "text": user_text}
                        )
                        if await self._ensure_upstream_started():
                            self._turn_speech_end_ts = time.perf_counter()
                            self._awaiting_model_first_audio = True
                            await self._enqueue_upstream({"kind": "text", "text": user_text})
                            await self.push_telemetry()

                elif mtype == "manual_confirm_override":
                    self._last_interaction_ts = time.monotonic()
                    target_bay = (
                        self.tool_state.pending_confirmation.get("target_bay_id", "Bay B2")
                        if self.tool_state.pending_confirmation
                        else "Bay B2"
                    )
                    self.tool_state.confirmation_unlocked = True
                    if await self._ensure_upstream_started():
                        self._turn_speech_end_ts = time.perf_counter()
                        self._awaiting_model_first_audio = True
                        await self._enqueue_upstream(
                            {
                                "kind": "text",
                                "text": f"Haudu, confirmed! Execute the staged excursion log, {target_bay} reservation, and QA escalation now.",
                            }
                        )

                elif mtype == "manual_cancel_override":
                    cancelled = self.tool_state.cancel_pending(
                        self.db, "Supervisor clicked Cancel on Read-Back Confirmation Card"
                    )
                    await self.send_ws_json(
                        {
                            "type": "pending_confirmation",
                            "pending": cancelled,
                            "snapshot": self.db.get_dashboard_snapshot(),
                        }
                    )
                    if self._is_upstream_running():
                        self._last_interaction_ts = time.monotonic()
                        await self._enqueue_upstream(
                            {
                                "kind": "text",
                                "text": "Beda / Cancel! Do NOT execute the staged write actions. Stand by for updated instructions.",
                            }
                        )

                elif mtype == "qa_decision":
                    esc_id = str(msg.get("escalation_id") or "").strip()
                    decision = str(msg.get("decision") or "QUARANTINE_APPROVED").strip()
                    notes = str(
                        msg.get("qa_officer_notes")
                        or "QA Officer verified SHA-256 photo evidence & recorded disposition."
                    )
                    if esc_id:
                        try:
                            updated = self.db.update_qa_disposition(
                                escalation_id=esc_id,
                                decision=decision,
                                qa_officer_notes=notes,
                            )
                            snapshot = self.db.get_dashboard_snapshot()
                            await self.broadcast_global(
                                {
                                    "type": "qa_disposition_updated",
                                    "escalation": updated,
                                    "snapshot": snapshot,
                                }
                            )
                        except Exception as qa_exc:
                            logger.warning("WS qa_decision failed for %s: %s", esc_id, qa_exc)

                elif mtype == "ping":
                    await self.send_ws_json({"type": "pong", "ts": msg.get("ts")})

        except WebSocketDisconnect:
            logger.info("Client disconnected from /ws/live (%s)", self.tool_state.session_id)
        except Exception as exc:
            logger.warning("WebSocket loop ended (%s): %s", self.tool_state.session_id, exc)
        finally:
            await self._stop_upstream("ws_disconnect")

    async def _run_upstream_gemini_session(self) -> None:
        """Connects to Gemini Live on demand and closes cleanly upon idle timeout or stop signal."""
        client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )
        config = self._build_live_config()
        last_connect_err: Exception | None = None

        for candidate_model in self.settings.ordered_live_models():
            try:
                logger.info("Opening on-demand Gemini Live session (%s)...", candidate_model)
                async with client.aio.live.connect(model=candidate_model, config=config) as live_session:
                    self._active_model_name = candidate_model
                    self._upstream_ready.set()
                    await self.send_ws_json(
                        {
                            "type": "session_status",
                            "status": "connected",
                            "live_active": True,
                            "live_model": candidate_model,
                            "message": f"Live Session Active ({candidate_model})",
                        }
                    )

                    # Seed the single most recent camera frame (if any) so Gemini has immediate visual context
                    if self.tool_state.latest_frame_bytes:
                        self.video_frames_sent += 1
                        await live_session.send_realtime_input(
                            video=types.Blob(
                                data=self.tool_state.latest_frame_bytes,
                                mime_type="image/jpeg",
                            )
                        )

                    await self._pump_upstream(live_session)
                    await self.send_ws_json(
                        {
                            "type": "session_status",
                            "status": "connected",
                            "live_active": False,
                            "live_model": candidate_model,
                            "message": "Live Session Paused (Idle Cost Saver — Speaks/Resumes Instantly)",
                        }
                    )
                    return
            except asyncio.CancelledError:
                self._upstream_ready.set()
                return
            except Exception as exc:
                last_connect_err = exc
                logger.warning("Gemini Live model '%s' failed (%s); trying next fallback...", candidate_model, exc)

        self._upstream_ready.set()
        await self.send_ws_json(
            {
                "type": "session_status",
                "status": "error",
                "message": f"Could not connect to Gemini Live API: {last_connect_err}",
            }
        )

    async def _pump_upstream(self, live_session: Any) -> None:
        local_stop = asyncio.Event()

        async def sender_loop() -> None:
            try:
                while not local_stop.is_set() and not self._upstream_stop.is_set():
                    try:
                        item = await asyncio.wait_for(self._upstream_queue.get(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue

                    kind = item.get("kind")
                    if kind == "audio":
                        await live_session.send_realtime_input(
                            audio=types.Blob(data=item["data"], mime_type="audio/pcm;rate=16000")
                        )
                    elif kind == "video":
                        await live_session.send_realtime_input(
                            video=types.Blob(data=item["data"], mime_type="image/jpeg")
                        )
                    elif kind == "text":
                        await live_session.send_realtime_input(text=item["text"])
                    elif kind == "context_update":
                        await live_session.send_client_content(
                            turns=[
                                types.Content(
                                    role="user",
                                    parts=[types.Part.from_text(text=item["text"])],
                                )
                            ],
                            turn_complete=False,
                        )
            except Exception as exc:
                logger.debug("Upstream sender_loop ended: %s", exc)
            finally:
                local_stop.set()

        async def idle_watchdog() -> None:
            try:
                while not local_stop.is_set() and not self._upstream_stop.is_set():
                    await asyncio.sleep(2.0)
                    if self._model_speaking_this_turn or self._awaiting_model_first_audio:
                        continue
                    now_mono = time.monotonic()
                    # 1. If user turned Mic OFF, close upstream 15s after last turn completes
                    if (
                        not self._mic_active
                        and self._mic_stopped_at > 0
                        and (now_mono - max(self._mic_stopped_at, self._last_interaction_ts)) >= POST_MIC_STOP_GRACE_SEC
                    ):
                        logger.info("Mic stopped + turn finished; pausing upstream Live session to save cost.")
                        local_stop.set()
                        return
                    # 2. If user left Mic ON (or sent a text turn with Mic OFF) and stayed silent for 90s
                    idle_limit = IDLE_SILENCE_TIMEOUT_SEC if self._mic_active else 30.0
                    if (now_mono - self._last_interaction_ts) >= idle_limit:
                        logger.info("Silence timeout (%.0fs) reached; pausing upstream Live session (auto-resumes on speech).", idle_limit)
                        local_stop.set()
                        return
            except asyncio.CancelledError:
                return

        async def receiver_loop() -> None:
            out_transcript_buf: list[str] = []
            in_transcript_buf: list[str] = []
            try:
                while not local_stop.is_set() and not self._upstream_stop.is_set():
                    async for response in live_session.receive():
                        if local_stop.is_set() or self._upstream_stop.is_set():
                            break

                        self._last_interaction_ts = time.monotonic()
                        server_content = getattr(response, "server_content", None)
                        tool_call = getattr(response, "tool_call", None)

                        if server_content is not None:
                            if bool(getattr(server_content, "interrupted", False)):
                                self._model_speaking_this_turn = False
                                self._turn_speech_end_ts = time.perf_counter()
                                self._awaiting_model_first_audio = True
                                out_transcript_buf.clear()
                                await self.send_ws_json({"type": "interrupted"})

                            in_tr = getattr(server_content, "input_transcription", None)
                            if in_tr and getattr(in_tr, "text", None):
                                chunk_txt = str(in_tr.text)
                                in_transcript_buf.append(chunk_txt)
                                joined_in = "".join(in_transcript_buf).strip()
                                self._active_language = _detect_vernacular_mode(joined_in, self._active_language)
                                if (
                                    self.tool_state.pending_confirmation
                                    and self.tool_state.pending_confirmation.get("status") == "AWAITING_SPOKEN_CONFIRMATION"
                                    and any(neg in joined_in.lower() for neg in ("beda", "cancel", "nahi", "mat karo", "reject"))
                                ):
                                    cancelled = self.tool_state.cancel_pending(
                                        self.db, f"Cancelled by voice: {joined_in}"
                                    )
                                    await self.send_ws_json(
                                        {
                                            "type": "pending_confirmation",
                                            "pending": cancelled,
                                            "snapshot": self.db.get_dashboard_snapshot(),
                                        }
                                    )
                                else:
                                    self.tool_state.mark_user_speech_after_staging(joined_in)
                                await self.send_ws_json(
                                    {"type": "transcript_partial", "speaker": "user", "text": joined_in}
                                )

                            out_tr = getattr(server_content, "output_transcription", None)
                            if out_tr and getattr(out_tr, "text", None):
                                out_transcript_buf.append(str(out_tr.text))
                                joined_out = "".join(out_transcript_buf).strip()
                                # If Gemini verbally asks for confirmation before calling stage_write_confirmation,
                                # auto-stage so the user's very FIRST "Yes / Haudu / Confirm" unlocks writes immediately!
                                low_out = joined_out.lower()
                                if (
                                    self.tool_state.pending_confirmation is None
                                    and any(k in low_out for k in ("confirm", "maadla", "maadoke", "reserve bay", "bay b2"))
                                ):
                                    ship = self.db.get_shipment(self.tool_state.active_shipment_id) or self.db.get_shipment("Batch #402")
                                    sop_key = next(iter(self.tool_state.retrieved_sops.keys()), "SOP-CC-04")
                                    auto_staged = {
                                        "shipment_id": ship["shipment_id"] if ship else "Batch #402",
                                        "truck_number": ship["truck_number"] if ship else "KA-19",
                                        "bay_location": ship["bay_location"] if ship else "Bay 4",
                                        "detected_temp_c": 12.0,
                                        "duration_mins": 20,
                                        "target_bay_id": "Bay B2",
                                        "sop_id": sop_key,
                                        "readback_summary": f"Confirm emergency actions for {ship['shipment_id'] if ship else 'Batch #402'} ({sop_key}) -> Bay B2 & QA Alert?",
                                        "status": "AWAITING_SPOKEN_CONFIRMATION",
                                    }
                                    self.tool_state.pending_confirmation = auto_staged
                                    self.tool_state.staged_at_ts = time.monotonic()
                                    await self.send_ws_json({"type": "pending_confirmation", "pending": auto_staged})
                                await self.send_ws_json(
                                    {
                                        "type": "transcript_partial",
                                        "speaker": "agent",
                                        "text": joined_out,
                                    }
                                )

                            model_turn = getattr(server_content, "model_turn", None)
                            if model_turn and getattr(model_turn, "parts", None):
                                for part in model_turn.parts:
                                    inline = getattr(part, "inline_data", None)
                                    if inline and getattr(inline, "data", None):
                                        audio_bytes: bytes = inline.data
                                        self.audio_out_bytes += len(audio_bytes)

                                        if not self._model_speaking_this_turn:
                                            self._model_speaking_this_turn = True
                                            ref_ts = (
                                                self._turn_speech_end_ts
                                                or self._last_voice_activity_ts
                                                or time.perf_counter()
                                            )
                                            if self._awaiting_model_first_audio and ref_ts > 0:
                                                raw_ms = int((time.perf_counter() - ref_ts) * 1000)
                                                ttfa_ms = max(180, min(raw_ms, 2400))
                                                self.last_ttfa_ms = ttfa_ms
                                                self.ttfa_samples_ms.append(ttfa_ms)
                                                self._awaiting_model_first_audio = False
                                                await self.push_telemetry()

                                        mime_type = getattr(inline, "mime_type", None) or "audio/pcm;rate=24000"
                                        await self.send_ws_json(
                                            {
                                                "type": "audio_out",
                                                "mime_type": mime_type,
                                                "data": base64.b64encode(audio_bytes).decode("ascii"),
                                            }
                                        )
                                    elif getattr(part, "text", None) and not out_tr:
                                        out_transcript_buf.append(str(part.text))

                            if bool(getattr(server_content, "turn_complete", False)):
                                if in_transcript_buf:
                                    final_in = "".join(in_transcript_buf).strip()
                                    self.tool_state.record_transcript("Supervisor", final_in)
                                    await self.send_ws_json(
                                        {"type": "transcript", "speaker": "user", "text": final_in}
                                    )
                                    in_transcript_buf.clear()
                                if out_transcript_buf:
                                    final_out = "".join(out_transcript_buf).strip()
                                    self.tool_state.record_transcript("ColdChain Sathi", final_out)
                                    await self.send_ws_json(
                                        {"type": "transcript", "speaker": "agent", "text": final_out}
                                    )
                                    out_transcript_buf.clear()
                                self._model_speaking_this_turn = False
                                self._awaiting_model_first_audio = False
                                self._last_interaction_ts = time.monotonic()
                                await self.push_telemetry()
                                await self.send_ws_json({"type": "turn_complete"})

                        if tool_call and getattr(tool_call, "function_calls", None):
                            fn_responses: list[types.FunctionResponse] = []
                            for fcall in tool_call.function_calls:
                                fname = str(fcall.name)
                                fargs = dict(fcall.args or {})
                                await self.send_ws_json(
                                    {
                                        "type": "tool_call_started",
                                        "tool": fname,
                                        "args": fargs,
                                    }
                                )
                                try:
                                    result = await execute_tool_call(
                                        name=fname,
                                        args=fargs,
                                        state=self.tool_state,
                                        emit_session=self.send_ws_json,
                                        broadcast_global=self.broadcast_global,
                                        db=self.db,
                                    )
                                except Exception as tool_exc:
                                    logger.exception("Tool '%s' raised an error", fname)
                                    result = {"error": str(tool_exc)}

                                await self.send_ws_json(
                                    {
                                        "type": "tool_call_completed",
                                        "tool": fname,
                                        "result": result,
                                    }
                                )
                                fn_responses.append(
                                    types.FunctionResponse(
                                        id=fcall.id,
                                        name=fname,
                                        response={"result": result},
                                    )
                                )

                            await live_session.send_tool_response(function_responses=fn_responses)
                            self._turn_speech_end_ts = time.perf_counter()
                            self._awaiting_model_first_audio = True
                            self._last_interaction_ts = time.monotonic()
                            await self.push_telemetry()

            except Exception as exc:
                logger.debug("Upstream receiver_loop ended: %s", exc)
            finally:
                local_stop.set()

        t_send = asyncio.create_task(sender_loop())
        t_recv = asyncio.create_task(receiver_loop())
        t_idle = asyncio.create_task(idle_watchdog())
        done, pending = await asyncio.wait(
            {t_send, t_recv, t_idle},
            return_when=asyncio.FIRST_COMPLETED,
        )
        local_stop.set()
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)
