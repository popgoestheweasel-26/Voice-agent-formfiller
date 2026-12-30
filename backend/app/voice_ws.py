"""One browser WebSocket = one voice session.

Browser -> server
  binary                 16 kHz mono PCM16 microphone audio (max 64 KB per frame)
  {"type":"hello", interaction_mode, form_state, today, timezone, mic_sensitivity}   (first)
  {"type":"text", text}                      typed message
  {"type":"flush"}                           end the current utterance now (pause)
  {"type":"barge_in", played_s, total_s}     the user talked over the reply (at played_s of
                                             total_s seconds, if known); audio follows
  {"type":"interaction_mode", mode}          user switched continuous/guided in the UI
  {"type":"mic_sensitivity", level}          low | normal | high: how quiet a voice still counts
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

Listening pauses while the assistant works: from the end of an utterance until its reply
has been sent, incoming microphone audio is dropped, so speech, other voices or the
assistant's own echo heard meanwhile never start another turn. Typed messages still queue.

Raw audio and transcript text are never written to the logs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from datetime import date
from typing import Any, Callable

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
HINT_REFRESH_S = 60.0   # how often the names Whisper expects are taken again


_WORD = re.compile(r"[a-z0-9']+")


ECHO_WINDOW_S = 2.5   # an echo can only contain what played shortly before the interruption
ECHO_TAIL_S = 1.0     # ...and it stops when playback stops: it ends within ~1 s of that point


def _longest_run(heard: list[str], said: list[str], min_end: float = 0.0) -> int:
    """Length of the longest stretch of consecutive words shared by both lists, counting
    only stretches that end at or after position min_end of `said`."""
    best = 0
    prev = [0] * (len(said) + 1)
    for w in heard:
        cur = [0] * (len(said) + 1)
        for j, s in enumerate(said, 1):
            if w == s:
                cur[j] = prev[j - 1] + 1
                if j >= min_end:
                    best = max(best, cur[j])
        prev = cur
    return best


def is_own_echo(heard: str, reply: str, played_s: float | None = None, total_s: float | None = None) -> bool:
    """True when what was "heard" after an interruption is just the assistant's own reply
    coming back through the speakers: it repeats one continuous stretch of the words that
    were playing just before the interruption, and that stretch reaches the point where
    playback stopped (an echo cannot outlast the sound). A user answering by repeating an
    option from earlier in the question ("Rahul Sharma from ABC Technologies") is kept.
    Short answers ("yes", "the second one") are never treated as echo."""
    words = _WORD.findall(heard.lower())
    said = _WORD.findall(reply.lower())
    min_end = 0.0
    if played_s is not None and total_s and total_s > 0 and said:
        # Words are spread evenly over the reply's duration: precise enough for a window.
        per_s = len(said) / total_s
        at = len(said) * min(played_s / total_s, 1.0)
        start = max(0, int((played_s - ECHO_WINDOW_S) * per_s) - 1)
        said = said[start:min(len(said), int(at) + 2)]
        min_end = at - start - max(2.0, ECHO_TAIL_S * per_s)
        min_words, contiguous = 3, 0.75
    else:
        min_words, contiguous = 6, 0.9   # position unknown (browser voice): only long, near-exact repeats
    if len(words) < min_words or not said:
        return False
    # Echo reproduces one continuous stretch of what was playing (allowing a misheard word);
    # a user's answer at most shares a fragment with it.
    overlap = sum(w in set(said) for w in words) / len(words)
    return overlap >= 0.8 and _longest_run(words, said, min_end) >= contiguous * len(words)


class VoiceSession:
    def __init__(self, ws: WebSocket, settings: Settings, catalog: Catalog, providers: Providers,
                 catalog_source: Callable[[], Catalog] | None = None,
                 recent_ids: Callable[[], list[str]] | None = None,
                 learn: Callable[[str, str, str], None] | None = None):
        self.ws = ws
        self.settings = settings
        self.catalog = catalog
        # The lists can be reloaded while a session is open (the CRM's clients, Configuration
        # tab): each turn takes the current ones, so a client loaded a minute ago can be named.
        self._catalog_source = catalog_source
        self._recent_ids = recent_ids
        self._learn = learn       # remember how a name was heard when the person chose it
        self._hint_at = 0.0
        self.providers = providers
        self.state = FormSnapshot()
        self.today = date.today()
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future] = {}
        self._turns: asyncio.Queue = asyncio.Queue(maxsize=8)
        self._busy = False   # a turn is being worked on: microphone audio is ignored
        self.last_reply = ""
        self._after_barge_in = False
        self._barge_at: tuple[float | None, float | None] = (None, None)
        self.engine: Engine | None = None
        self.speech = None
        self.hint: str | None = None
        self._refresh_hint()
        self.segmenter = Segmenter(VadConfig(end_silence_ms=settings.end_silence_ms,
                                             max_utterance_s=settings.max_utterance_s))
        self.segmenter.set_sensitivity(settings.mic_sensitivity)

    def _refresh_hint(self) -> None:
        """Names Whisper is told to expect: those of the latest activities first."""
        self._hint_at = time.monotonic()
        if self.catalog is None or not self.settings.whisper_name_hints:
            self.hint = None
            return
        try:
            recent = self._recent_ids() if self._recent_ids else []
        except Exception:  # noqa: BLE001 - the hint is an aid; without it speech still works
            log.exception("recent names could not be read")
            recent = []
        self.hint = self.catalog.name_hints(first=recent) or None

    def _use_current_lists(self) -> None:
        current = self._catalog_source() if self._catalog_source else self.catalog
        if current is not None and current is not self.catalog:
            self.catalog = current
            if self.engine is not None:
                self.engine.use_catalog(current)
            self._refresh_hint()
        elif time.monotonic() - self._hint_at > HINT_REFRESH_S:
            self._refresh_hint()                  # an activity saved since: its names come first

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
        if message.get("type") == "assistant" and message.get("text"):
            self.last_reply = str(message["text"])
            self._after_barge_in = False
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
        self.segmenter.set_sensitivity(hello.get("mic_sensitivity") or self.settings.mic_sensitivity)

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
                             strict=self.settings.strict_validation, mode=interaction, learn=self._learn)
        greet = self.engine.greeting()                     # "Hello." (guided mode: and its first question)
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
                self.accept_audio(data)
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

    def accept_audio(self, data: bytes) -> None:
        if len(data) > MAX_AUDIO_FRAME or self._busy:
            return  # paused while filling the form
        self._on_events(self.segmenter.feed(data))

    def _on_events(self, events: list[tuple[str, bytes]]) -> None:
        for kind, payload in events:
            if kind == "start":
                asyncio.create_task(self._state("hearing"))
            elif kind == "discarded":
                asyncio.create_task(self._state("listening"))
            elif kind == "utterance":
                # Pause listening now; it resumes when this turn's reply has been sent.
                self._busy = True
                self.segmenter.reset()
                self._enqueue(("audio", payload))
                return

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
        elif kind == "barge_in":
            self._after_barge_in = True
            try:
                self._barge_at = (float(msg["played_s"]), float(msg["total_s"]))
            except (KeyError, TypeError, ValueError):
                self._barge_at = (None, None)
        elif kind == "flush":
            self._on_events(self.segmenter.flush())
        elif kind == "mic_sensitivity":
            self.segmenter.set_sensitivity(msg.get("level"))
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
            self._busy = True
            try:
                await self._turn(kind, payload)
            except Exception:  # noqa: BLE001 - one bad turn must not end the session
                log.exception("turn failed")
                await self._send({"type": "assistant", "kind": "error",
                                  "text": "Something went wrong processing that. Your form is unchanged."})
                await self._state("listening")
            finally:
                if self._turns.empty():
                    self.segmenter.reset()
                    self._busy = False

    async def _turn(self, kind: str, payload: Any) -> None:
        assert self.engine is not None
        if kind == "mode_changed":
            q = self.engine._next_question() if payload == "guided" else None  # noqa: SLF001
            text = f"Switched to {payload} mode. {q or ''}".strip()
            await self._send({"type": "assistant", "text": text, "kind": "question" if q else "info"})
            return
        self._use_current_lists()
        if kind == "audio":
            await self._state("transcribing")
            try:
                text = await self.speech.transcribe(payload, hint=self.hint)  # type: ignore[union-attr]
            except ProviderError as e:
                await self._send({"type": "error", "message": str(e), "recoverable": True})
                await self._state("error")
                return
            if not text:
                await self._state("listening")
                return
            if self._after_barge_in:
                self._after_barge_in = False
                if is_own_echo(text, self.last_reply, *self._barge_at):
                    # The interruption was the assistant hearing itself: ignore it.
                    log.info("discarded an utterance that was the assistant's own echo")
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
