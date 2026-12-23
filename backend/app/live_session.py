"""Bridge between one browser WebSocket and one Gemini Live session.

Browser -> server
  binary frames         16 kHz mono PCM16 microphone audio
  {"type":"hello", form_state, mode, timezone, today, resumption_handle?}   (first message)
  {"type":"text", text}                     typed message / "repeat" request
  {"type":"audio_end"}                      microphone paused
  {"type":"mode", mode}                     user switched mode in the UI
  {"type":"form_state", state, manual_fields}   form changed (manual edits)
  {"type":"patch_result" | "action_result", request_id, result, state}

Server -> browser
  binary frames         24 kHz mono PCM16 assistant speech
  {"type":"status", status}  {"type":"error", message, recoverable}
  {"type":"input_transcript"|"output_transcript", text}
  {"type":"interrupted"} {"type":"turn_complete"} {"type":"tool", name}
  {"type":"apply_patch", request_id, patch}  {"type":"action", request_id, action, payload}
  {"type":"mode", mode}  {"type":"resumption_handle", handle}  {"type":"go_away", time_left}
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import date
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from .catalog import Catalog
from .config import Settings
from .prompts import build_system_instruction, mode_change_note, session_start_note
from .schemas import FormSnapshot
from .tools import ToolHandler, build_tool_declarations

log = logging.getLogger("voice")

FRONTEND_TIMEOUT_S = 10.0


class VoiceBridge:
    def __init__(self, ws: WebSocket, settings: Settings, catalog: Catalog):
        self.ws = ws
        self.settings = settings
        self.catalog = catalog
        self.state = FormSnapshot()
        self.mode = "continuous"
        self.today = date.today()
        self._tz = "UTC"
        self.session: Any = None
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future] = {}
        self._speech_since_review: list[str] | None = None
        self._tool_tasks: set[asyncio.Task] = set()
        self.tools = ToolHandler(catalog, self, lambda: self.today, strict=settings.strict_validation)

    # ------------------------------------------------------- FrontendPort
    def current_state(self) -> FormSnapshot:
        return self.state

    async def apply_patch(self, patch: dict) -> dict:
        return await self._request({"type": "apply_patch", "patch": patch})

    async def request_action(self, action: str, payload: dict) -> dict:
        return await self._request({"type": "action", "action": action, "payload": payload})

    def user_speech_since_review(self) -> str:
        return " ".join(self._speech_since_review or [])

    def mark_review_opened(self) -> None:
        self._speech_since_review = []

    async def set_mode(self, mode: str) -> None:
        self.mode = mode
        await self._send({"type": "mode", "mode": mode})

    # ------------------------------------------------------------ helpers
    async def _send(self, message: dict) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(message))

    async def _send_audio(self, data: bytes) -> None:
        async with self._send_lock:
            await self.ws.send_bytes(data)

    async def _request(self, message: dict) -> dict:
        request_id = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = fut
        try:
            await self._send({**message, "request_id": request_id})
            return await asyncio.wait_for(fut, FRONTEND_TIMEOUT_S)
        except asyncio.TimeoutError:
            return {"error": "the form did not respond; ask the user to fill this field manually"}
        finally:
            self._pending.pop(request_id, None)

    def _update_state(self, raw: Any) -> None:
        if isinstance(raw, dict):
            try:
                self.state = FormSnapshot.model_validate(raw)
            except Exception:  # noqa: BLE001 - keep the last good state
                log.warning("ignored invalid form snapshot", exc_info=True)

    async def _note(self, text: str, respond: bool) -> None:
        """Tell the model something. respond=True makes it a user turn it answers."""
        try:
            if respond:
                await self.session.send_realtime_input(text=text)
            else:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": text}]}, turn_complete=False
                )
        except Exception:  # noqa: BLE001
            log.warning("could not send note to Gemini", exc_info=True)

    def _config(self, handle: str | None) -> dict[str, Any]:
        return {
            "response_modalities": ["AUDIO"],
            "system_instruction": build_system_instruction(
                self.today, self._tz, self.mode, self.state, strict=self.settings.strict_validation
            ),
            "tools": [{"function_declarations": build_tool_declarations(self.settings.strict_validation)}],
            "input_audio_transcription": {},
            "output_audio_transcription": {},
            "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": self.settings.voice_name}}},
            # Lifts the 15-minute audio session limit.
            "context_window_compression": {"sliding_window": {}},
            "session_resumption": {"handle": handle},
        }

    # ---------------------------------------------------------------- run
    async def run(self) -> None:
        try:
            hello = json.loads(await self.ws.receive_text())
        except (WebSocketDisconnect, json.JSONDecodeError):
            return
        if hello.get("type") != "hello":
            await self._send({"type": "error", "message": "protocol error: expected hello", "recoverable": False})
            return
        self._update_state(hello.get("form_state"))
        self.mode = hello.get("mode") if hello.get("mode") in ("continuous", "guided") else "continuous"
        self._tz = str(hello.get("timezone") or "UTC")[:64]
        try:
            self.today = date.fromisoformat(hello.get("today"))
        except (TypeError, ValueError):
            self.today = date.today()
        handle = hello.get("resumption_handle") or None

        if not self.settings.gemini_api_key:
            await self._send({
                "type": "error", "recoverable": False,
                "message": "GEMINI_API_KEY is not set on the server. Add it to backend/.env and restart.",
            })
            return

        await self._send({"type": "status", "status": "connecting"})
        client = genai.Client(
            api_key=self.settings.gemini_api_key,
            http_options={"api_version": self.settings.api_version},
        )
        try:
            async with client.aio.live.connect(model=self.settings.live_model, config=self._config(handle)) as session:
                self.session = session
                await self._send({"type": "status", "status": "ready", "resumed": bool(handle)})
                if not handle:
                    await self._note(session_start_note(self.mode), respond=True)
                upstream = asyncio.create_task(self._browser_to_gemini())
                downstream = asyncio.create_task(self._gemini_to_browser())
                done, pending = await asyncio.wait({upstream, downstream}, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                for t in done:
                    if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                        raise t.exception()  # type: ignore[misc]
        except WebSocketDisconnect:
            pass
        except Exception as e:  # noqa: BLE001
            log.exception("voice session failed")
            try:
                await self._send({"type": "error", "recoverable": True, "message": f"Gemini connection failed: {e}"})
            except Exception:  # noqa: BLE001
                pass
        finally:
            for t in self._tool_tasks:
                t.cancel()
            for fut in self._pending.values():
                if not fut.done():
                    fut.cancel()

    async def _browser_to_gemini(self) -> None:
        while True:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("bytes"):
                await self.session.send_realtime_input(
                    audio=types.Blob(data=message["bytes"], mime_type="audio/pcm;rate=16000")
                )
                continue
            if not message.get("text"):
                continue
            try:
                data = json.loads(message["text"])
            except json.JSONDecodeError:
                continue
            kind = data.get("type")
            if kind == "text" and str(data.get("text", "")).strip():
                text = str(data["text"]).strip()[:2000]
                if self._speech_since_review is not None:
                    self._speech_since_review.append(text)
                await self.session.send_realtime_input(text=text)
            elif kind == "audio_end":
                await self.session.send_realtime_input(audio_stream_end=True)
            elif kind == "mode" and data.get("mode") in ("continuous", "guided"):
                self.mode = data["mode"]
                await self._note(mode_change_note(self.mode), respond=True)
            elif kind == "form_state":
                self._update_state(data.get("state"))
                fields = [str(f) for f in (data.get("manual_fields") or [])][:20]
                if fields:
                    await self._note(
                        f"[System note: the user edited these fields by hand: {', '.join(fields)}. "
                        "Treat the current values as correct; call get_form_state if you need them.]",
                        respond=False,
                    )
            elif kind in ("patch_result", "action_result"):
                self._update_state(data.get("state"))
                fut = self._pending.get(str(data.get("request_id")))
                if fut and not fut.done():
                    fut.set_result(data.get("result") or {})

    async def _gemini_to_browser(self) -> None:
        while True:
            received = 0
            async for msg in self.session.receive():
                received += 1
                await self._handle_server_message(msg)
            if received == 0:
                # receive() ended without any message: the upstream connection closed.
                await self._send({"type": "error", "recoverable": True, "message": "The Gemini session ended."})
                return

    async def _handle_server_message(self, msg: Any) -> None:
        if msg.session_resumption_update:
            u = msg.session_resumption_update
            if u.resumable and u.new_handle:
                await self._send({"type": "resumption_handle", "handle": u.new_handle})
        if msg.go_away:
            await self._send({"type": "go_away", "time_left": str(msg.go_away.time_left)})
        if msg.tool_call and msg.tool_call.function_calls:
            for fc in msg.tool_call.function_calls:
                task = asyncio.create_task(self._run_tool(fc))
                self._tool_tasks.add(task)
                task.add_done_callback(self._tool_tasks.discard)
        sc = msg.server_content
        if not sc:
            return
        if sc.interrupted:
            await self._send({"type": "interrupted"})
        if sc.input_transcription and sc.input_transcription.text:
            text = sc.input_transcription.text
            if self._speech_since_review is not None:
                self._speech_since_review.append(text)
            await self._send({"type": "input_transcript", "text": text})
        if sc.output_transcription and sc.output_transcription.text:
            await self._send({"type": "output_transcript", "text": sc.output_transcription.text})
        if sc.model_turn and sc.model_turn.parts:
            for part in sc.model_turn.parts:
                if part.inline_data and part.inline_data.data:
                    await self._send_audio(part.inline_data.data)
        if sc.turn_complete:
            await self._send({"type": "turn_complete"})

    async def _run_tool(self, fc: Any) -> None:
        await self._send({"type": "tool", "name": fc.name})
        result = await self.tools.handle(fc.name, dict(fc.args or {}))
        log.info("tool %s(%s) -> %s", fc.name, fc.args, result)
        try:
            await self.session.send_tool_response(
                function_responses=[types.FunctionResponse(id=fc.id, name=fc.name, response=result)]
            )
        except Exception:  # noqa: BLE001
            log.warning("could not send tool response", exc_info=True)
