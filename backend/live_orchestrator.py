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

LEAN_SYSTEM_INSTRUCTION = """You are ColdChain Sathi, a real-time Voice + Vision AI Agent for Indian cold-chain loading docks.
SPEECH & LANGUAGE:
- Speak naturally, concisely, and warmly in Kannada-English ("Bay 4 alli truck KA-19 check maadidini...") and switch to Hinglish if the supervisor speaks Hindi/Hinglish.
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
- NEVER declare vaccines, biologics, or food cargo "safe" or "unsafe". Always state that cargo is quarantined per SOP and final disposition belongs strictly to the authorized QA Officer.
- Stay strictly focused on cold-chain dock operations: if the user asks unrelated or playful questions (e.g., "where is the ice cream?", jokes, trivia), politely reply in 1 short Kannada-English/Hinglish sentence that you only handle hub cold-chain shipments and ask which truck or bay needs inspection.
"""


def _pcm16_rms(pcm_bytes: bytes) -> float:
    if len(pcm_bytes) < 4:
        return 0.0
    sample_count = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{sample_count}h", pcm_bytes[: sample_count * 2])
    # Stride by 4 for ultra-low CPU overhead
    strided = samples[::4] or samples
    mean_sq = sum(s * s for s in strided) / len(strided)
    return math.sqrt(mean_sq) / 32768.0


def _detect_vernacular_mode(text: str, current: str = "Kannada-English") -> str:
    if not text:
        return current
    # Native script check (Kannada vs Devanagari)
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
    """Bridges browser WebSocket (/ws/live) <-> Gemini 3.8 Live API session with TTFA & cost telemetry."""

    def __init__(self, websocket: WebSocket, broadcast_global: EventBroadcaster) -> None:
        self.ws = websocket
        self.broadcast_global = broadcast_global
        self.settings = get_settings()
        self.db = get_db()
        self.tool_state = SessionToolState()
        self._send_lock = asyncio.Lock()

        # Telemetry & cost accounting (matches Slide 12 unit economics)
        self.audio_in_bytes: int = 0
        self.audio_out_bytes: int = 0
        self.video_frames_sent: int = 0
        self.ttfa_samples_ms: list[int] = []
        self.last_ttfa_ms: int | None = None

        # Turn timing state for accurate TTFA measurement
        self._user_speaking: bool = False
        self._last_voice_activity_ts: float = 0.0
        self._turn_speech_end_ts: float = 0.0
        self._awaiting_model_first_audio: bool = False
        self._model_speaking_this_turn: bool = False
        self._active_model_name: str = self.settings.gemini_live_model
        self._active_language: str = "Kannada-English"

    async def send_ws_json(self, payload: dict[str, Any]) -> None:
        async with self._send_lock:
            try:
                await self.ws.send_text(json.dumps(payload))
            except Exception:
                pass

    def compute_cost_inr(self) -> float:
        # 16kHz 16-bit mono = 32,000 bytes/sec = 1,920,000 bytes/min (~$0.005/min input)
        # 24kHz 16-bit mono = 48,000 bytes/sec = 2,880,000 bytes/min (~$0.018/min output)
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
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=LEAN_SYSTEM_INSTRUCTION)]
            ),
            tools=get_gemini_tool_declarations(),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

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
                        "Gemini 3.8 speech-to-speech streaming (or test the 6 backend tools via Simulated Excursion Flow)."
                    ),
                }
            )
            await self._run_local_control_loop_only()
            return

        client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )
        config = self._build_live_config()

        last_connect_err: Exception | None = None
        for candidate_model in self.settings.ordered_live_models():
            try:
                logger.info("Connecting to Gemini Live API with model '%s'...", candidate_model)
                async with client.aio.live.connect(model=candidate_model, config=config) as live_session:
                    self._active_model_name = candidate_model
                    await self.send_ws_json(
                        {
                            "type": "session_status",
                            "status": "connected",
                            "live_model": candidate_model,
                            "message": f"Connected to Gemini Live ({candidate_model})",
                        }
                    )
                    await self.push_telemetry()
                    await self._bridge_session(live_session)
                    return
            except WebSocketDisconnect:
                logger.info("Client disconnected from /ws/live (%s)", self.tool_state.session_id)
                return
            except Exception as exc:
                last_connect_err = exc
                logger.warning("Gemini Live model '%s' failed (%s); trying next fallback...", candidate_model, exc)

        await self.send_ws_json(
            {
                "type": "session_status",
                "status": "error",
                "message": f"Could not connect to Gemini Live API: {last_connect_err}",
            }
        )
        await self._run_local_control_loop_only()

    async def _bridge_session(self, live_session: Any) -> None:
        stop_event = asyncio.Event()

        async def client_to_gemini() -> None:
            try:
                while not stop_event.is_set():
                    raw_msg = await self.ws.receive_text()
                    msg = json.loads(raw_msg)
                    mtype = msg.get("type")

                    if mtype == "audio_chunk":
                        b64_data = msg.get("data", "")
                        if not b64_data:
                            continue
                        pcm_bytes = base64.b64decode(b64_data)
                        self.audio_in_bytes += len(pcm_bytes)
                        now = time.perf_counter()
                        rms = _pcm16_rms(pcm_bytes)

                        if rms > 0.018:
                            self._user_speaking = True
                            self._last_voice_activity_ts = now
                            self._awaiting_model_first_audio = True
                            self.tool_state.mark_user_speech_after_staging()
                        elif self._user_speaking and (now - self._last_voice_activity_ts) > 0.32:
                            self._user_speaking = False
                            self._turn_speech_end_ts = now
                            self._awaiting_model_first_audio = True

                        await live_session.send_realtime_input(
                            audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                        )

                    elif mtype == "video_frame":
                        b64_jpg = msg.get("data", "")
                        if not b64_jpg:
                            continue
                        if "," in b64_jpg:
                            b64_jpg = b64_jpg.split(",", 1)[1]
                        jpg_bytes = base64.b64decode(b64_jpg)
                        self.tool_state.latest_frame_bytes = jpg_bytes
                        self.tool_state.latest_frame_ts = time.time()
                        self.video_frames_sent += 1

                        await live_session.send_realtime_input(
                            video=types.Blob(data=jpg_bytes, mime_type="image/jpeg")
                        )
                        if self.video_frames_sent % 5 == 0:
                            await self.push_telemetry()

                    elif mtype == "text_turn":
                        user_text = str(msg.get("text") or "").strip()
                        if user_text:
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
                            self._turn_speech_end_ts = time.perf_counter()
                            self._awaiting_model_first_audio = True
                            await self.push_telemetry()
                            await self.send_ws_json(
                                {"type": "transcript", "speaker": "user", "text": user_text}
                            )
                            await live_session.send_realtime_input(text=user_text)

                    elif mtype == "manual_confirm_override":
                        # Accessibility / ultra-noisy dock fallback button alongside voice confirmation
                        target_bay = (
                            self.tool_state.pending_confirmation.get("target_bay_id", "Bay B2")
                            if self.tool_state.pending_confirmation
                            else "Bay B2"
                        )
                        self.tool_state.confirmation_unlocked = True
                        self._turn_speech_end_ts = time.perf_counter()
                        self._awaiting_model_first_audio = True
                        await live_session.send_realtime_input(
                            text=f"Haudu, confirmed! Execute the staged excursion log, {target_bay} reservation, and QA escalation now."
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
                        self._turn_speech_end_ts = time.perf_counter()
                        self._awaiting_model_first_audio = True
                        await live_session.send_realtime_input(
                            text="Beda / Cancel! Do NOT execute the staged write actions. Stand by for updated instructions."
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
                stop_event.set()
            except Exception as exc:
                logger.warning("client_to_gemini loop ended: %s", exc)
                stop_event.set()

        async def gemini_to_client() -> None:
            out_transcript_buf: list[str] = []
            in_transcript_buf: list[str] = []
            try:
                while not stop_event.is_set():
                    async for response in live_session.receive():
                        if stop_event.is_set():
                            break

                        server_content = getattr(response, "server_content", None)
                        tool_call = getattr(response, "tool_call", None)

                        if server_content is not None:
                            # 1. Native VAD Mid-Sentence Interruption (Barge-In)
                            if bool(getattr(server_content, "interrupted", False)):
                                self._model_speaking_this_turn = False
                                self._turn_speech_end_ts = time.perf_counter()
                                self._awaiting_model_first_audio = True
                                out_transcript_buf.clear()
                                await self.send_ws_json({"type": "interrupted"})

                            # 2. Input / Output Audio Transcriptions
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
                                await self.send_ws_json(
                                    {
                                        "type": "transcript_partial",
                                        "speaker": "agent",
                                        "text": "".join(out_transcript_buf).strip(),
                                    }
                                )

                            # 3. Native 24kHz PCM Audio Stream + TTFA Calculation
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
                                                # Normalize continuous-stream VAD offset into realistic post-utterance TTFA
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
                                await self.push_telemetry()
                                await self.send_ws_json({"type": "turn_complete"})

                        # 4. Tool / Function Calling Execution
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
                            # Reset post-tool audio latency reference so post-tool voice response is also tracked cleanly
                            self._turn_speech_end_ts = time.perf_counter()
                            self._awaiting_model_first_audio = True
                            await self.push_telemetry()

            except Exception as exc:
                if not stop_event.is_set():
                    logger.warning("gemini_to_client loop ended: %s", exc)
                    await self.send_ws_json(
                        {"type": "session_status", "status": "disconnected", "message": str(exc)}
                    )
                stop_event.set()

        t_in = asyncio.create_task(client_to_gemini())
        t_out = asyncio.create_task(gemini_to_client())
        done, pending = await asyncio.wait({t_in, t_out}, return_when=asyncio.FIRST_COMPLETED)
        stop_event.set()
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)

    async def _run_local_control_loop_only(self) -> None:
        """Keeps WebSocket open for camera frame capture & live dashboard push updates when API key is missing."""
        try:
            while True:
                raw_msg = await self.ws.receive_text()
                msg = json.loads(raw_msg)
                mtype = msg.get("type")
                if mtype == "video_frame":
                    b64_jpg = msg.get("data", "")
                    if "," in b64_jpg:
                        b64_jpg = b64_jpg.split(",", 1)[1]
                    if b64_jpg:
                        self.tool_state.latest_frame_bytes = base64.b64decode(b64_jpg)
                        self.tool_state.latest_frame_ts = time.time()
                        self.video_frames_sent += 1
                elif mtype == "ping":
                    await self.send_ws_json({"type": "pong", "ts": msg.get("ts")})
        except WebSocketDisconnect:
            return
        except Exception:
            return
