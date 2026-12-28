"""FastAPI entry point: option search, provider health, activity save, speech output, voice WebSocket,
and the separate meeting recorder (app/meetings)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, ValidationError

from .catalog import Catalog
from .config import get_settings
from .db import Database
from .form_spec import ACTIVITY_FORMATS, FIELD_LABELS, MAX_FILE_BYTES, MAX_FILES, OPTION_KINDS, REQUIRED_FIELDS
from .providers.base import ProviderError
from .providers.piper_tts import MAX_TTS_CHARS
from .meetings.api import router as meetings_router
from .meetings.recorder import finish_leftover_audio
from .meetings.store import MeetingStore
from .providers.registry import Providers
from .voice_ws import VoiceSession
from .notes import sanitize_notes
from .schemas import ActivityCreate, FormSnapshot, Option
from .validation import validate_snapshot

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database(settings.database_path)
    app.state.db = db
    app.state.catalog = db.load_catalog()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    app.state.providers = Providers(settings)
    app.state.sessions = 0
    # Meeting recorder: its own database file and audio folder.
    app.state.settings = settings
    app.state.meetings = MeetingStore(settings.meetings_database_path, settings.meetings_dir)
    app.state.meetings.mark_interrupted()
    finish_leftover_audio(app.state.meetings)
    app.state.live_meetings = {}
    app.state.meeting_jobs = {}
    app.state.summary_tasks = set()
    if settings.whisper_preload:
        # Load Whisper once, in the background, so the first utterance is not slow.
        async def preload() -> None:
            try:
                await asyncio.to_thread(app.state.providers.whisper().preload)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("whisper").warning("whisper preload failed: %s", e)
        app.state.preload = asyncio.create_task(preload())
    if settings.tts_engine == "piper" and settings.piper_preload:
        async def preload_piper() -> None:
            try:
                await asyncio.to_thread(app.state.providers.piper().preload)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("piper").warning("piper preload failed: %s", e)
        app.state.preload_piper = asyncio.create_task(preload_piper())
    yield
    # Server stopping mid-meeting: keep the audio file intact. At the next start the meeting is
    # marked "interrupted" with its transcript, the audio becomes a WAV, and it can be summarised.
    for m in list(app.state.live_meetings.values()):
        m.close_audio()


app = FastAPI(title="Activity Voice Assistant", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(meetings_router)


def catalog() -> Catalog:
    return app.state.catalog


@app.get("/api/health")
def health() -> dict:
    # meetings_recording: check it is 0 before restarting the service (a restart ends them).
    return {"ok": True, "meetings_recording": len(getattr(app.state, "live_meetings", {}))}


@app.get("/api/providers/health")
async def providers_health() -> dict:
    """Status of Whisper, Ollama and Piper. Only local services are checked."""
    return await app.state.providers.health()


@app.get("/api/meta")
def meta() -> dict:
    return {
        "activity_formats": ACTIVITY_FORMATS,
        "required_fields": list(REQUIRED_FIELDS),
        "field_labels": FIELD_LABELS,
        "max_files": MAX_FILES,
        "max_file_bytes": MAX_FILE_BYTES,
        "strict_validation": settings.strict_validation,
        "tts_engine": settings.tts_engine,
        "barge_in": settings.barge_in_sensitivity,
        "meeting": {"reminder_s": settings.meeting_reminder_s, "max_s": settings.meeting_max_s,
                    "resume_s": settings.meeting_resume_s, "keep_audio": settings.meeting_keep_audio},
    }


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TTS_CHARS)


@app.post("/api/tts")
async def tts(body: SpeakRequest, request: Request) -> Response:
    """Speak an assistant reply with Piper. Returns audio/wav. Text is not logged."""
    origin = request.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        raise HTTPException(403, "origin not allowed")
    if settings.tts_engine != "piper":
        raise HTTPException(503, "Piper is turned off (TTS_ENGINE=browser)")
    try:
        wav = await app.state.providers.piper().synthesize(body.text)
    except ProviderError as e:
        raise HTTPException(503, str(e)) from e
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/options/{kind}")
def search_options(kind: str, q: str = Query("", max_length=100), limit: int = Query(10, ge=1, le=50)) -> list[dict]:
    if kind not in OPTION_KINDS:
        raise HTTPException(404, f"unknown option kind {kind}")
    return [s.option.to_option().model_dump() for s in catalog().search(kind, q, limit)]


def _safe_filename(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" .")
    return name[:120] or "file"


@app.post("/api/activities")
async def create_activity(activity: str = Form(...), files: list[UploadFile] = File(default=[])) -> dict:
    try:
        data = ActivityCreate.model_validate(json.loads(activity))
    except (json.JSONDecodeError, ValidationError) as e:
        raise HTTPException(422, f"invalid activity: {e}") from e
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files")

    cat = catalog()

    def canonical(o: Option | None, kind: str) -> Option | None:
        """Catalog options are replaced by the server's copy; others are kept as given."""
        if o is None:
            return None
        known = cat.get(o.id, kind)
        return known.to_option() if known else Option(id=o.id[:80], label=o.label.strip()[:300], sublabel=o.sublabel)

    snapshot = FormSnapshot(
        fund_client=canonical(data.fund_client, "clients"),
        corporate_access=data.corporate_access,
        deal=canonical(data.deal, "deals"),
        date=data.date,
        time=data.time,
        topic=data.topic.strip(),
        activity_format=data.activity_format.strip(),
        companies=[o for o in (canonical(c, "companies") for c in data.companies) if o],
        research=[o for o in (canonical(r, "research") for r in data.research) if o],
        cc_internal_team=data.cc_internal_team,
        notes_html=sanitize_notes(data.notes_html),
        files=[f.filename or "file" for f in files],
    )
    problems = validate_snapshot(snapshot, cat, settings.strict_validation)
    if problems:
        raise HTTPException(422, {"problems": problems})

    contents: list[tuple[str, bytes]] = []
    for f in files:
        content = await f.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise HTTPException(413, f"{f.filename} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        contents.append((_safe_filename(f.filename or "file"), content))

    payload = snapshot.model_dump(exclude={"sources", "notes_text", "files"})
    saved = app.state.db.save_activity(payload, data.transcription, [name for name, _ in contents])
    folder = settings.upload_dir / saved["id"]
    for name, content in contents:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
    return {"ok": True, **saved, "files": [name for name, _ in contents]}


@app.get("/api/activities")
def list_activities(limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    return app.state.db.list_activities(limit)


@app.websocket("/ws/voice")
async def voice(ws: WebSocket) -> None:
    origin = ws.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        await ws.close(code=1008)
        return
    if app.state.sessions >= settings.max_sessions:
        await ws.close(code=1013)  # try again later
        return
    await ws.accept()
    app.state.sessions += 1
    try:
        await VoiceSession(ws, settings, catalog(), app.state.providers).run()
    finally:
        app.state.sessions -= 1
    try:
        await ws.close()
    except RuntimeError:
        pass
