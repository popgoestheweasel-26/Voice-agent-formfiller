"""Meeting recording over a WebSocket, with live transcription and a summary at the end.

A meeting belongs to the server, not to the connection: if the connection drops or the page
is reloaded, the meeting keeps going (its reminder timer included) and the browser can
resume it within MEETING_RESUME_SECONDS. The browser keeps the last minutes of audio and
re-sends exactly what the server has not received, so nothing is lost or transcribed twice.

Browser -> server
  {"type":"hello", title, nonce}       start (the same nonce again joins the same meeting)
  {"type":"resume", id, key}           re-attach after a dropped connection / reload
  binary                               16 kHz mono PCM16 microphone audio (max 64 KB per frame)
  {"type":"gap", bytes}                audio that was lost (recorded as silence, keeps the timing)
  {"type":"continue"}                  "continue recording" after a reminder
  {"type":"stop"}                      end the meeting and summarise

Server -> browser
  {"type":"started", id, key, reminder_s, max_s, resume_s, elapsed_s, speech:{model}, llm:{model, ok, detail}}
  {"type":"resumed", id, received_bytes, elapsed_s, reminder}
  {"type":"segment", idx, start_s, end_s, text}           live transcript
  {"type":"progress", recorded_s, elapsed_s, pending}     every ~2 s
  {"type":"reminder", n, elapsed_s, message, stops_in_s}  every MEETING_REMINDER_MINUTES (15)
  {"type":"continued", by}                                 by = "button" | "voice"
  {"type":"ended", id, reason, pending}                    reason: stopped | max_length | disconnected
  {"type":"error", message, recoverable, code?}

A reminder never stops or pauses the recording: if nobody answers, recording simply goes on.
Only the safety cap (MEETING_MAX_MINUTES, 8 h) ends a meeting by itself.

Audio is cut at pauses into windows of about 10-28 s and each window is transcribed by the
form assistant's Whisper model while the meeting goes on; lines are saved at once. Finished
parts of the transcript are summarised in the background (cached), so when the meeting ends
only the last part is left. Audio and transcript text are never written to the logs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import shutil
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import WebSocket, WebSocketDisconnect

from ..audio.vad import SAMPLE_RATE, Segmenter, VadConfig
from ..config import Settings
from ..integration import events
from ..providers.base import ProviderError
from .store import MeetingStore, now_iso
from .summarize import chunk_budget, part_notes, prompt_lines, split_parts, summarize

log = logging.getLogger("meetings")

MAX_AUDIO_FRAME = 64 * 1024
BYTES_PER_SECOND = SAMPLE_RATE * 2
PROGRESS_EVERY_S = 2.0
TICK_S = 0.25
# Said while a reminder is showing, these answer it like the Continue button does.
CONTINUE_PHRASE = re.compile(
    r"\b(continue|keep|extend|carry on)\b.{0,15}\b(recording|record|going|meeting)\b|\byes,? (please )?continue\b",
    re.IGNORECASE)

Notify = Callable[[dict], Awaitable[None]]


def pcm_to_wav(pcm: Path, wav_path: Path) -> None:
    with wave.open(str(wav_path), "wb") as w, pcm.open("rb") as src:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        while block := src.read(1 << 20):
            w.writeframes(block)
    pcm.unlink(missing_ok=True)


def finish_leftover_audio(store: MeetingStore) -> None:
    """At startup: turn raw audio left by a stopped server into WAV files."""
    for pcm in store.audio_dir.glob("*.pcm"):
        try:
            pcm_to_wav(pcm, pcm.with_suffix(".wav"))
            store.update(pcm.stem, has_audio=1)
        except Exception:  # noqa: BLE001
            log.exception("could not convert leftover meeting audio")


def span_text(seconds: float) -> str:
    if seconds < 59.5:  # only with a test setting below one minute
        return f"{int(round(seconds))} seconds"
    m = int(round(seconds / 60))
    h, r = divmod(m, 60)
    parts = ([f"{h} hour{'s' if h != 1 else ''}"] if h else []) + ([f"{r} minute{'s' if r != 1 else ''}"] if r or not h else [])
    return " ".join(parts)


def reminder_message(elapsed_s: float) -> str:
    span = span_text(elapsed_s)
    verb = "has" if span in ("1 minute", "1 hour") else "have"
    return f"{span[0].upper()}{span[1:]} {verb} passed. Would you like to continue recording?"


# ------------------------------------------------------------- windows
class Windower:
    """Cuts the microphone stream into windows for Whisper: whole utterances joined until about
    `min_s` of audio, cut at the next pause, never longer than `max_s`. Fewer, longer clips
    are much cheaper than one Whisper call per sentence (Whisper pads every clip to 30 s) and
    give it whole sentences. A window also closes after `pause_s` of silence, so lines appear
    soon after people stop talking."""

    def __init__(self, min_s: float = 10.0, max_s: float = 28.0, pause_s: float = 1.2):
        self.seg = Segmenter(VadConfig(end_silence_ms=600, max_utterance_s=int(max_s) - 1, min_speech_ms=250))
        self.min_b = int(min_s * BYTES_PER_SECOND)
        self.max_b = int(max_s * BYTES_PER_SECOND)
        self.pause_b = int(pause_s * BYTES_PER_SECOND)
        self.pos = 0
        self.parts: list[tuple[int, bytes]] = []   # (start byte, utterance pcm) of the open window

    @property
    def _start(self) -> int:
        return self.parts[0][0]

    @property
    def _end(self) -> int:
        return self.parts[-1][0] + len(self.parts[-1][1])

    def _emit(self) -> list[tuple[float, bytes]]:
        if not self.parts:
            return []
        start = self._start
        out = bytearray()
        for s, pcm in self.parts:
            out += bytes(s - start - len(out)) if s - start > len(out) else b""   # silence between utterances
            out += pcm
        self.parts = []
        return [(start / BYTES_PER_SECOND, bytes(out))]

    def _add(self, start: int, pcm: bytes) -> list[tuple[float, bytes]]:
        out: list[tuple[float, bytes]] = []
        if self.parts and start + len(pcm) - self._start > self.max_b:
            out += self._emit()
        self.parts.append((max(start, self._end if self.parts else start), pcm))
        if self._end - self._start >= self.min_b:
            out += self._emit()
        return out

    def feed(self, data: bytes) -> list[tuple[float, bytes]]:
        """Feed audio; returns finished windows as (start second, pcm)."""
        out: list[tuple[float, bytes]] = []
        events = self.seg.feed(data)
        self.pos += len(data)
        for kind, pcm in events:
            if kind == "utterance":
                out += self._add(self.pos - len(pcm), pcm)
        if self.parts and not self.seg.in_speech and self.pos - self._end >= self.pause_b:
            out += self._emit()
        return out

    def skip(self, nbytes: int) -> list[tuple[float, bytes]]:
        """Lost audio: close what is open and move the clock on."""
        out = self.flush()
        self.pos += nbytes
        return out

    def flush(self) -> list[tuple[float, bytes]]:
        out: list[tuple[float, bytes]] = []
        for kind, pcm in self.seg.flush():
            if kind == "utterance":
                out += self._add(self.pos - len(pcm), pcm)
        self.seg.reset()
        return out + self._emit()


# ------------------------------------------------------------- summary
async def run_summary(store: MeetingStore, llm: Any, meeting_id: str, settings: Settings,
                      notify: Notify | None = None) -> None:
    """Writes the summary. Only a complete, checked summary is saved as done; on failure the
    meeting is marked failed with the reason (the transcript and any earlier summary stay)."""
    store.update(meeting_id, status="summarizing", error=None)
    if notify:
        await notify({"type": "status", "status": "summarizing"})

    async def progress(step: int, total: int) -> None:
        if notify:
            await notify({"type": "summary_progress", "step": step, "total": total})

    try:
        summary = await summarize(store.segments(meeting_id), llm, num_ctx=settings.ollama_num_ctx,
                                  timeout_s=settings.meeting_llm_timeout_s, on_progress=progress,
                                  cache=store, meeting_id=meeting_id)
    except ProviderError as e:
        store.update(meeting_id, status="failed", error=f"Summary failed: {e}. The transcript is saved; press Summarise to try again.")
        _announce(store, meeting_id, events.MEETING_SUMMARY_FAILED)
        return
    except Exception:  # noqa: BLE001
        log.exception("summary failed")
        store.update(meeting_id, status="failed", error="Summary failed unexpectedly. The transcript is saved; press Summarise to try again.")
        _announce(store, meeting_id, events.MEETING_SUMMARY_FAILED)
        return
    meeting = store.get(meeting_id) or {}
    summary["warnings"] = list(meeting.get("warnings") or []) + summary.get("warnings", [])
    fields: dict[str, Any] = {"status": "done", "summary": summary, "error": None}
    if not meeting.get("title") and summary.get("title"):
        fields["title"] = summary["title"][:200]
    store.update(meeting_id, **fields)
    _announce(store, meeting_id, events.MEETING_SUMMARIZED)


def _announce(store: MeetingStore, meeting_id: str, event_type: str) -> None:
    """Tell other applications (integration channel); does nothing when it is off."""
    if events.enabled():
        meeting = store.get(meeting_id)
        if meeting:
            events.publish(event_type, {"meeting": events.meeting_data(meeting)})


class MeetingJob:
    """Transcribes windows in order while recording, summarises finished parts in the
    background, then writes the summary. Owned by the app, so it finishes even if the
    browser goes away."""

    def __init__(self, meeting_id: str, store: MeetingStore, speech: Any, llm: Any, settings: Settings,
                 llm_ok: bool = True):
        self.id = meeting_id
        self.store = store
        self.speech = speech
        self.llm = llm
        self.settings = settings
        self.notify: Notify | None = None
        self.on_text: Callable[[str], None] | None = None
        self.pending = 0
        self.failed_windows = 0
        self.last_error = ""
        self._queue: asyncio.Queue = asyncio.Queue()
        self._pcm: Path | None = None
        self._notes_task: asyncio.Task | None = None
        self._notes_on = settings.meeting_live_summary and llm_ok
        self.audio_warnings: list[str] = []
        self.task = asyncio.create_task(self._run())

    def add(self, start_s: float, pcm: bytes) -> None:
        self.pending += 1
        self._queue.put_nowait((start_s, pcm))

    def finish(self, pcm: Path | None = None) -> None:
        """No more audio. `pcm`: the raw recording, saved as WAV by the job."""
        self._pcm = pcm
        self._queue.put_nowait(None)

    async def _send(self, msg: dict) -> None:
        if self.notify:
            try:
                await self.notify(msg)
            except Exception:  # noqa: BLE001 - browser gone; keep working
                pass

    async def _transcribe(self, start_s: float, pcm: bytes) -> None:
        try:
            lines = await self.speech.transcribe_segments(pcm)
        except ProviderError as e:
            lines = []
            self.failed_windows += 1
            self.last_error = str(e)
            await self._send({"type": "error", "recoverable": True, "message": f"Part of the recording could not be transcribed: {e}"})
        except Exception:  # noqa: BLE001
            lines = []
            self.failed_windows += 1
            log.exception("meeting transcription failed")
        finally:
            self.pending -= 1
        for ln in lines:
            text = str(ln.get("text", "")).strip()
            if not text:
                continue
            a, b = start_s + float(ln.get("start", 0)), start_s + float(ln.get("end", 0))
            try:
                idx = self.store.add_segment(self.id, a, max(a, b), text)
            except Exception as e:  # noqa: BLE001 - e.g. disk full: keep transcribing, say so once
                log.exception("could not save a meeting line")
                self.failed_windows += 1
                if not self.last_error:
                    await self._send({"type": "error", "recoverable": True,
                                      "message": f"A transcript line could not be saved ({e}). Check the server's disk space."})
                self.last_error = f"saving failed: {e}"
                continue
            if idx is None:
                continue  # already saved (sent twice around a reconnect)
            await self._send({"type": "segment", "idx": idx, "start_s": round(a, 2), "end_s": round(max(a, b), 2), "text": text})
            if self.on_text:
                self.on_text(text)

    def _maybe_summarise_parts(self) -> None:
        """When a part of the transcript is complete, summarise it now (cached) so the end of
        the meeting has less to do. Runs beside transcription, one part at a time."""
        if not self._notes_on or (self._notes_task and not self._notes_task.done()):
            return
        parts = split_parts(prompt_lines(self.store.segments(self.id)), chunk_budget(self.settings.ollama_num_ctx))
        if len(parts) < 2:
            return

        async def work() -> None:
            for i in range(len(parts) - 1):   # the last part is still growing
                try:
                    await part_notes(self.llm, parts, i, num_ctx=self.settings.ollama_num_ctx,
                                     timeout_s=self.settings.meeting_llm_timeout_s, cache=self.store, meeting_id=self.id)
                except ProviderError as e:
                    log.warning("live summary paused: %s", e)
                    self._notes_on = False   # Ollama is down: the summary will be written at the end (or later)
                    return
        self._notes_task = asyncio.create_task(work())

    async def _run(self) -> None:
        while (item := await self._queue.get()) is not None:
            try:
                await self._transcribe(*item)
                if self.pending == 0:
                    self._maybe_summarise_parts()
            except Exception:  # noqa: BLE001 - one bad window must not stop the meeting
                log.exception("meeting window failed")
        self.on_text = None
        if self._pcm is not None:
            try:
                await asyncio.to_thread(pcm_to_wav, self._pcm, self._pcm.with_suffix(".wav"))
                self.store.update(self.id, has_audio=1)
            except Exception:  # noqa: BLE001
                log.exception("could not save meeting audio")
        if self._notes_task is not None:
            await asyncio.gather(self._notes_task, return_exceptions=True)
        try:
            warnings = list(self.audio_warnings)
            if self.failed_windows:
                warnings.append(f"{self.failed_windows} part(s) of the recording could not be transcribed"
                                + (f" ({self.last_error})" if self.last_error else "") + ". The summary covers the rest.")
            if warnings:
                self.store.update(self.id, warnings=warnings)
            self.store.update(self.id, status="summarizing")
        except Exception:  # noqa: BLE001
            log.exception("could not update the meeting before its summary")
        await run_summary(self.store, self.llm, self.id, self.settings, self._send)


# ---------------------------------------------------------------- meeting
class LiveMeeting:
    """A meeting being recorded. Kept in app.state.live_meetings while it records."""

    def __init__(self, meeting_id: str, nonce: str, store: MeetingStore, speech: Any, llm: Any, llm_ok: bool,
                 settings: Settings, registry: dict[str, "LiveMeeting"]):
        self.id = meeting_id
        self.nonce = nonce
        self.key = secrets.token_urlsafe(18)
        self.store = store
        self.settings = settings
        self.registry = registry
        self.started = time.monotonic()
        self.received = 0
        self.windower = Windower()
        self.client: Notify | None = None
        self.detached_at: float | None = self.started
        self.reminders = 0
        self.reminder_open = False
        self.end_reason: str | None = None
        self._last_progress = 0.0
        self._audio = store.audio_path(meeting_id, "pcm").open("wb") if settings.meeting_keep_audio else None
        self.job = MeetingJob(meeting_id, store, speech, llm, settings, llm_ok)
        self.job.notify = self.send
        self.job.on_text = self._heard
        registry[meeting_id] = self
        self._clock_task = asyncio.create_task(self._clock())

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self.started

    @property
    def recorded_s(self) -> float:
        return self.received / BYTES_PER_SECOND

    # ------------------------------------------------------- clients
    async def send(self, msg: dict) -> None:
        client = self.client
        if client is None:
            return
        try:
            await client(msg)
        except Exception:  # noqa: BLE001 - connection gone: the meeting carries on
            self.detach(client)

    def attach(self, notify: Notify) -> None:
        self.client = notify
        self.detached_at = None

    def detach(self, notify: Notify) -> None:
        if self.client is notify:
            self.client = None
            self.detached_at = time.monotonic()

    def reminder_state(self) -> dict | None:
        if not self.reminder_open:
            return None
        at = self.reminders * self.settings.meeting_reminder_s
        return {"n": self.reminders, "elapsed_s": round(at, 1), "message": reminder_message(at)}

    # --------------------------------------------------------- audio
    def _write_audio(self, data: bytes) -> None:
        if not self._audio:
            return
        try:
            self._audio.write(data)
        except OSError as e:  # disk full or gone: the transcript matters more than the WAV
            log.error("meeting %s: audio no longer saved: %s", self.id, e)
            try:
                self._audio.close()
            except OSError:
                pass
            self._audio = None
            self.job.audio_warnings.append(f"The audio file stopped being saved at {span_text(self.recorded_s)} ({e}); "
                                           "the transcript continued.")
            asyncio.get_running_loop().create_task(self.send({
                "type": "error", "recoverable": True,
                "message": "The server could not save the audio any more (disk full?). Transcription continues."}))

    def feed(self, data: bytes) -> None:
        self._write_audio(data)
        self.received += len(data)
        for start_s, pcm in self.windower.feed(data):
            self.job.add(start_s, pcm)

    def gap(self, nbytes: int) -> None:
        """Audio lost while disconnected: silence in the recording, so times stay right."""
        nbytes = max(0, min(int(nbytes), int(self.settings.meeting_resume_s * 2 * BYTES_PER_SECOND)))
        nbytes -= nbytes % 2
        for start_s, pcm in self.windower.skip(nbytes):
            self.job.add(start_s, pcm)
        zeros = bytes(min(nbytes, 1 << 20))
        left = nbytes
        while left > 0 and self._audio:
            self._write_audio(zeros[:min(left, len(zeros))])
            left -= len(zeros)
        self.received += nbytes

    async def progress(self) -> None:
        now = time.monotonic()
        if now - self._last_progress >= PROGRESS_EVERY_S:
            self._last_progress = now
            await self.send({"type": "progress", "recorded_s": round(self.recorded_s, 1),
                             "elapsed_s": round(self.elapsed_s, 1), "pending": self.job.pending})

    # ------------------------------------------------------ reminders
    async def answer_reminder(self, by: str) -> None:
        if self.reminder_open:
            self.reminder_open = False
            await self.send({"type": "continued", "by": by})

    def _heard(self, text: str) -> None:
        if self.reminder_open and self.end_reason is None and CONTINUE_PHRASE.search(text):
            asyncio.create_task(self.answer_reminder("voice"))

    async def _clock(self) -> None:
        """Server-side timer: reminders every MEETING_REMINDER_MINUTES, the safety cap, and the
        end of a meeting whose browser did not come back."""
        s = self.settings
        try:
            while self.end_reason is None:
                elapsed = self.elapsed_s
                if elapsed >= s.meeting_max_s:
                    await self.end("max_length")
                    return
                if self.detached_at is not None and time.monotonic() - self.detached_at >= s.meeting_resume_s:
                    await self.end("disconnected")
                    return
                due = int(elapsed // s.meeting_reminder_s)
                if due > self.reminders:
                    self.reminders = due
                    self.reminder_open = True
                    stops_in = s.meeting_max_s - elapsed
                    await self.send({"type": "reminder", "n": due, "elapsed_s": round(due * s.meeting_reminder_s, 1),
                                     "message": reminder_message(due * s.meeting_reminder_s),
                                     "stops_in_s": round(stops_in, 1) if stops_in <= s.meeting_reminder_s else None})
                await asyncio.sleep(TICK_S)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("meeting clock failed")
            await self.end("error")

    def close_audio(self) -> None:
        if self._audio:
            self._audio.close()
            self._audio = None

    # ------------------------------------------------------------ end
    async def end(self, reason: str) -> None:
        if self.end_reason is not None:
            return
        self.end_reason = reason
        self.registry.pop(self.id, None)
        for start_s, pcm in self.windower.flush():
            self.job.add(start_s, pcm)
        pcm_path = None
        if self._audio:
            try:
                self._audio.close()
                pcm_path = self.store.audio_path(self.id, "pcm")
            except OSError:
                log.exception("could not close the meeting audio")
            self._audio = None
        self.store.update(self.id, status="transcribing", ended_at=now_iso(), recorded_s=round(self.recorded_s, 2),
                          end_reason=reason)
        self.job.on_text = None
        self.job.finish(pcm_path)
        await self.send({"type": "ended", "id": self.id, "reason": reason, "pending": self.job.pending})
        self.client = None
        self.job.notify = None  # the browser follows progress via GET /api/meetings/{id}
        if asyncio.current_task() is not self._clock_task:
            self._clock_task.cancel()


def audio_disk_free(path: Path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


# --------------------------------------------------------------- socket
async def meeting_socket(ws: WebSocket, st: Any) -> None:
    """One browser connection. It creates a meeting or re-attaches to one."""
    settings: Settings = st.settings
    live: dict[str, LiveMeeting] = st.live_meetings
    lock = asyncio.Lock()

    async def notify(msg: dict) -> None:
        async with lock:
            await ws.send_text(json.dumps(msg))

    try:
        first = json.loads(await ws.receive_text())
    except (WebSocketDisconnect, json.JSONDecodeError, KeyError, RuntimeError):
        return
    if not isinstance(first, dict) or first.get("type") not in ("hello", "resume"):
        await notify({"type": "error", "message": "protocol error: expected hello", "recoverable": False})
        return

    meeting: LiveMeeting | None = None
    if first["type"] == "resume":
        m = live.get(str(first.get("id", "")))
        if m is None or not secrets.compare_digest(m.key, str(first.get("key", ""))):
            await notify({"type": "error", "code": "not_live", "recoverable": False,
                          "message": "This recording has already ended. Everything recorded up to then was saved."})
            return
        meeting = m
        if meeting.client is not None:
            await meeting.send({"type": "error", "code": "replaced", "recoverable": False,
                                "message": "This recording continued in another window."})
        await notify({"type": "resumed", "id": m.id, "received_bytes": m.received, "elapsed_s": round(m.elapsed_s, 1),
                      "reminder": m.reminder_state()})
        meeting.attach(notify)
    else:
        nonce = str(first.get("nonce", ""))[:64]
        meeting = next((m for m in live.values() if nonce and m.nonce == nonce), None)
        speech, llm = st.providers.whisper(), st.providers.ollama()
        lh = await llm.health()
        if meeting is None:
            if len(live) >= settings.max_meeting_sessions:
                await notify({"type": "error", "recoverable": False,
                              "message": "Too many meetings are being recorded on this server. Try again later."})
                return
            sh = await speech.health()
            if not sh.ok:
                await notify({"type": "error", "recoverable": False, "message": f"Speech recognition is not available: {sh.detail}"})
                return
            title = str(first.get("title") or "").strip()[:200]
            meeting = LiveMeeting(st.meetings.create(title), nonce, st.meetings, speech, llm, lh.ok, settings, live)
            job, mid = meeting.job, meeting.id
            st.meeting_jobs[mid] = job
            job.task.add_done_callback(lambda _t: st.meeting_jobs.pop(mid, None))
        await notify({
            "type": "started", "id": meeting.id, "key": meeting.key, "reminder_s": settings.meeting_reminder_s,
            "max_s": settings.meeting_max_s, "resume_s": settings.meeting_resume_s, "elapsed_s": round(meeting.elapsed_s, 1),
            "keep_audio": settings.meeting_keep_audio,
            "speech": {"model": getattr(speech, "model_name", "")},
            "llm": {"model": getattr(llm, "model", ""), "ok": lh.ok, "detail": lh.detail},
        })
        meeting.attach(notify)
        if settings.meeting_keep_audio and audio_disk_free(st.meetings.audio_dir) < 600 * 1024 * 1024:
            await notify({"type": "error", "recoverable": True,
                          "message": "Less than 600 MB of disk space is free; a long recording may not fit."})
        if not lh.ok:
            await notify({"type": "error", "recoverable": True,
                          "message": f"{lh.detail}. The meeting is still recorded and transcribed; "
                                     "the summary can be written later with Summarise."})

    failed_frame = False
    try:
        while meeting.end_reason is None:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if meeting.client is not notify:
                break  # another window took over this recording
            if (data := message.get("bytes")) is not None:
                if len(data) <= MAX_AUDIO_FRAME and len(data) % 2 == 0:
                    try:
                        meeting.feed(data)
                    except Exception:  # noqa: BLE001 - never drop the browser over one frame
                        if not failed_frame:
                            log.exception("meeting %s: audio frame failed", meeting.id)
                        failed_frame = True
                    await meeting.progress()
                continue
            try:
                msg = json.loads(message.get("text") or "")
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            kind = msg.get("type")
            if kind == "continue":
                await meeting.answer_reminder("button")
            elif kind == "gap":
                meeting.gap(int(msg.get("bytes") or 0))
            elif kind == "stop":
                await meeting.end("stopped")
    except WebSocketDisconnect:
        pass
    finally:
        meeting.detach(notify)  # the meeting carries on; the browser may resume it
