"""One browser WebSocket = one voice session.

Browser -> server
  binary                 16 kHz mono PCM16 microphone audio (max 64 KB per frame)
  {"type":"hello", interaction_mode, form_state, today, timezone}   (first)
  {"type":"text", text}                      typed message
  {"type":"flush"}                           end the current utterance now (pause)
  {"type":"interaction_mode", mode}          user switched continuous/guided in the UI
  {"type":"form_state", state, manual_fields}
  {"type":"patch_result"|"action_result", request_id, result, state}

Server -> browser
  {"type":"ready", speech:{...}, llm:{...}, local}
  {"type":"state", state}   idle|listening|hearing|transcribing|processing|updating_fields|
                            needs_clarification|ready_for_review|saving|error
  {"type":"user_transcript", text, source}
  {"type":"assistant", text, kind}
  {"type":"apply_patch", request_id, patch}   {"type":"action", request_id, action, payload}
  {"type":"mode", mode}   {"type":"error", message, recoverable}

Raw audio and transcript text are never written to the logs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import date
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from .assistant.engine import Engine
from .audio.vad import Segmenter, VadConfig
from .catalog import Catalog
from .config import Settings
from .providers.base import ProviderError
from .providers.registry import Providers
from .schemas import FormSnapshot

log = logging.getLogger("voice")

MAX_AUDIO_FRAME = 64 * 1024
MAX_TEXT_FRAME = 512 * 1024
MAX_TYPED_CHARS = 1500
FRONTEND_TIMEOUT_S = 10.0


class VoiceSession:
    def __init__(self, ws: WebSocket, settings: Settings, catalog: Catalog, providers: Providers):
        self.ws = ws
        self.settings = settings
        self.catalog = catalog
        self.providers = providers
        self.state = FormSnapshot()
        self.today = date.today()
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future] = {}
        self._turns: asyncio.Queue = asyncio.Queue(maxsize=8)
        self.engine: Engine | None = None
        self.speech = None
        self.segmenter = Segmenter(VadConfig(end_silence_ms=settings.end_silence_ms,
                                             max_utterance_s=settings.max_utterance_s))

    # ------------------------------------------------------- FrontendPort
    def current_state(self) -> FormSnapshot:
        return self.state

    async def apply_patch(self, patch: dict) -> dict:
        await self._state("updating_fields")
        return await self._request({"type": "apply_patch", "patch": patch})

    async def request_action(self, action: str, payload: dict) -> dict:
        if action == "submit":
            await self._state("saving")
        return await self._request({"type": "action", "action": action, "payload": payload})

    async def set_mode(self, mode: str) -> None:
        await self._send({"type": "mode", "mode": mode})

    # ------------------------------------------------------------ helpers
    async def _send(self, message: dict) -> None:
        async with self._send_lock:
            await self.ws.send_text(json.dumps(message))

    async def _state(self, state: str) -> None:
        await self._send({"type": "state", "state": state})

    async def _request(self, message: dict) -> dict:
        request_id = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = fut
        try:
            await self._send({**message, "request_id": request_id})
            return await asyncio.wait_for(fut, FRONTEND_TIMEOUT_S)
        except asyncio.TimeoutError:
            return {"error": "the form did not respond"}
        finally:
            self._pending.pop(request_id, None)

    def _update_state(self, raw: Any) -> None:
        if isinstance(raw, dict):
            try:
                self.state = FormSnapshot.model_validate(raw)
            except Exception:  # noqa: BLE001
                log.warning("ignored invalid form snapshot")

    # ---------------------------------------------------------------- run
    async def run(self) -> None:
        try:
            hello = json.loads(await self.ws.receive_text())
        except (WebSocketDisconnect, json.JSONDecodeError, KeyError):
            return
        if not isinstance(hello, dict) or hello.get("type") != "hello":
            await self._send({"type": "error", "message": "protocol error: expected hello", "recoverable": False})
            return
        self._update_state(hello.get("form_state"))
        try:
            self.today = date.fromisoformat(str(hello.get("today")))
        except ValueError:
            self.today = date.today()
        interaction = hello.get("interaction_mode") if hello.get("interaction_mode") in ("continuous", "guided") else "continuous"

        speech, llm = self.providers.pipeline()
        self.speech = speech
        llm_health = await llm.health()
        await self._send({
            "type": "ready", "local": speech.local and llm.local,
            "speech": {"provider": speech.name, "model": getattr(speech, "model_name", getattr(speech, "model", ""))},
            "llm": {"provider": llm.name, "model": getattr(llm, "model", ""), "ok": llm_health.ok, "detail": llm_health.detail},
        })
        if not llm_health.ok:
            await self._send({"type": "error", "recoverable": True,
                              "message": f"{llm_health.detail}. Voice and typed input will not be processed until it is fixed; your form is unchanged."})

        self.engine = Engine(self.catalog, self, llm, lambda: self.today,
                             strict=self.settings.strict_validation, mode=interaction)
        greet = self.engine.greeting()
        await self._send({"type": "assistant", "text": greet.reply, "kind": greet.kind})
        await self._state("listening")

        worker = asyncio.create_task(self._turn_worker())
        try:
            await self._receive_loop()
        except WebSocketDisconnect:
            pass
        finally:
            worker.cancel()
            for fut in self._pending.values():
                if not fut.done():
                    fut.cancel()

    async def _receive_loop(self) -> None:
        while True:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            if (data := message.get("bytes")) is not None:
                if len(data) > MAX_AUDIO_FRAME:
                    continue
                self._on_events(self.segmenter.feed(data))
                continue
            text = message.get("text")
            if not text or len(text) > MAX_TEXT_FRAME:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            await self._on_json(msg)

    def _on_events(self, events: list[tuple[str, bytes]]) -> None:
        for kind, payload in events:
            if kind == "start":
                asyncio.create_task(self._state("hearing"))
            elif kind == "discarded":
                asyncio.create_task(self._state("listening"))
            elif kind == "utterance":
                self._enqueue(("audio", payload))

    def _enqueue(self, item: tuple[str, Any]) -> None:
        try:
            self._turns.put_nowait(item)
        except asyncio.QueueFull:
            asyncio.create_task(self._send({"type": "assistant", "kind": "info",
                                            "text": "One moment, I'm still working on what you said."}))

    async def _on_json(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "text":
            t = str(msg.get("text", "")).strip()[:MAX_TYPED_CHARS]
            if t:
                self._enqueue(("text", t))
        elif kind == "flush":
            self._on_events(self.segmenter.flush())
        elif kind == "interaction_mode" and msg.get("mode") in ("continuous", "guided") and self.engine:
            self.engine.set_mode(msg["mode"])
            self._enqueue(("mode_changed", msg["mode"]))
        elif kind == "form_state":
            self._update_state(msg.get("state"))
            fields = [str(f) for f in (msg.get("manual_fields") or [])][:20]
            if fields and self.engine:
                self.engine.note_manual_edits(fields)
        elif kind in ("patch_result", "action_result"):
            self._update_state(msg.get("state"))
            fut = self._pending.get(str(msg.get("request_id")))
            if fut and not fut.done():
                result = msg.get("result")
                fut.set_result(result if isinstance(result, dict) else {})

    async def _turn_worker(self) -> None:
        while True:
            kind, payload = await self._turns.get()
            try:
                await self._turn(kind, payload)
            except Exception:  # noqa: BLE001 - one bad turn must not end the session
                log.exception("turn failed")
                await self._send({"type": "assistant", "kind": "error",
                                  "text": "Something went wrong processing that. Your form is unchanged."})
                await self._state("listening")

    async def _turn(self, kind: str, payload: Any) -> None:
        assert self.engine is not None
        if kind == "mode_changed":
            q = self.engine._next_question() if payload == "guided" else None  # noqa: SLF001
            text = f"Switched to {payload} mode. {q or ''}".strip()
            await self._send({"type": "assistant", "text": text, "kind": "question" if q else "info"})
            return
        if kind == "audio":
            await self._state("transcribing")
            try:
                text = await self.speech.transcribe(payload)  # type: ignore[union-attr]
            except ProviderError as e:
                await self._send({"type": "error", "message": str(e), "recoverable": True})
                await self._state("error")
                return
            if not text:
                await self._state("listening")
                return
            await self._send({"type": "user_transcript", "text": text, "source": "speech"})
        else:
            text = payload
        await self._state("processing")
        out = await self.engine.handle(text)
        if out is None:
            await self._state("listening")
            return
        await self._send({"type": "assistant", "text": out.reply, "kind": out.kind})
        await self._state(out.state)
