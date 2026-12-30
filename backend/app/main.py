"""FastAPI entry point: option search, provider health, activity save, speech output, voice WebSocket,
and the separate meeting recorder (app/meetings)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .activities import save_activity
from .catalog import Catalog
from .config import get_settings
from .db import Database
from .form_spec import ACTIVITY_FORMATS, FIELD_LABELS, MAX_FILE_BYTES, MAX_FILES, OPTION_KINDS, REQUIRED_FIELDS
from .providers.base import ProviderError
from .providers.piper_tts import MAX_TTS_CHARS
from .meetings.api import router as meetings_router
from .meetings.recorder import finish_leftover_audio
from .meetings.store import MeetingStore
from .integration import events as integration_events
from .integration.api import router as integration_router
from .integration import crm, crm_clients, crm_config
from .integration.store import IntegrationStore
from .integration.webhooks import WebhookSender, config_problem
from .providers.registry import Providers
from .voice_ws import VoiceSession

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
    start_integration(app)
    start_crm(app)
    if settings.whisper_preload:
        # Load Whisper once, in the background, so the first utterance is not slow.
        async def preload() -> None:
            try:
                await asyncio.to_thread(app.state.providers.whisper().preload)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("whisper").warning("whisper preload failed: %s", e)
        app.state.preload = asyncio.create_task(preload())
    voice = app.state.providers.tts()
    if voice is not None and settings.piper_preload:
        if settings.tts_engine == "kokoro" and voice.name == "piper":
            logging.getLogger("tts").warning("Kokoro voice not available, speaking with Piper: run "
                                             "python -m app.download_models (and pip install kokoro-onnx)")
        async def preload_voice() -> None:
            try:
                await asyncio.to_thread(voice.preload)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("tts").warning("%s preload failed: %s", voice.name, e)
        app.state.preload_piper = asyncio.create_task(preload_voice())
    yield
    # Server stopping mid-meeting: keep the audio file intact. At the next start the meeting is
    # marked "interrupted" with its transcript, the audio becomes a WAV, and it can be summarised.
    for m in list(app.state.live_meetings.values()):
        m.close_audio()
    for task in app.state.integration_tasks:
        task.cancel()
    integration_events.configure(None)


def start_integration(app: FastAPI) -> None:
    """The channel for other applications (app/integration). Off unless API_KEYS or WEBHOOK_URL is set."""
    log = logging.getLogger("integration")
    app.state.integration = None
    app.state.webhook_sender = None
    app.state.integration_tasks = []
    if not settings.api_keys and not settings.webhook_url:
        integration_events.configure(None)
        return
    store = IntegrationStore(settings.database_path)
    app.state.integration = store
    sender = None
    if settings.webhook_url:
        problem = config_problem(settings.webhook_url, settings.webhook_secret)
        if problem:
            log.warning("webhooks are off: %s", problem)
        else:
            sender = WebhookSender(store, settings.webhook_url, settings.webhook_secret)
            app.state.webhook_sender = sender
            app.state.integration_tasks.append(asyncio.create_task(sender.run()))
    integration_events.configure(store, deliver=sender is not None, wake=sender.wake if sender else None)

    async def housekeeping() -> None:
        while True:
            try:
                removed = await asyncio.to_thread(store.cleanup, settings.event_retention_days)
                if removed:
                    log.info("removed %d events older than %d days", removed, settings.event_retention_days)
            except Exception:  # noqa: BLE001
                log.exception("event cleanup failed")
            await asyncio.sleep(24 * 3600)
    app.state.integration_tasks.append(asyncio.create_task(housekeeping()))
    log.info("integration channel on: %d API key(s), webhooks %s", len(settings.api_keys),
             "on" if sender else "off")


def start_crm(app: FastAPI) -> None:
    """Company CRM (app/integration/crm.py). The sender always runs; it sends only while a CRM
    address is set and sending is on (backend/.env, or the Configuration tab, which overrides it)."""
    log = logging.getLogger("crm")
    store = crm_config.CrmConfigStore(settings.crm_config_path, settings)
    app.state.crm_config = store
    sender = crm.CrmSender(settings.database_path, settings.upload_dir, settings, app.state.db.get_activity,
                           store.current)
    app.state.crm = sender
    app.state.integration_tasks.append(asyncio.create_task(sender.run()))
    # The CRM's own client list (crm_clients.py): loaded into the Fund Client list, refreshed.
    app.state.crm_clients = crm_clients.ClientSourceStore(
        settings.crm_config_path.with_name("crm_clients.json"), settings)
    crm_config.rebuild_catalog(app.state)
    sync = crm_clients.ClientSync(app.state.crm_clients, app.state.db, sender.headers, sender.ids,
                                  lambda: crm_config.rebuild_catalog(app.state), settings.crm_timeout_s)
    app.state.crm_client_sync = sync
    app.state.integration_tasks.append(asyncio.create_task(sync.run()))
    cfg = store.current()
    if store.read_problem or cfg.problem():
        if cfg.url or store.saved():
            log.warning("not sending to the CRM: %s", store.read_problem or cfg.problem())
        return
    missing = [n for n, v in (("Bearer token", cfg.bearer_token), ("X-Api-Key", cfg.api_key),
                               ("ClientAccessKey", cfg.client_access_key)) if not v]
    log.info("sending saved activities to the CRM at %s%s", cfg.url,
             f" (not set: {', '.join(missing)})" if missing else "")


app = FastAPI(title="Activity Voice Assistant", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(meetings_router)
app.include_router(integration_router)
app.include_router(crm.router)
app.include_router(crm_config.router)


def learn_heard_name(kind: str, heard: str, option_id: str) -> None:
    """The voice assistant heard a name the person then chose from the list: remember it, and
    give the lists the new spelling (open sessions take it from their next sentence)."""
    app.state.db.learn_name(kind, heard, option_id)
    crm_config.rebuild_catalog(app.state)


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
        "mic_sensitivity": settings.mic_sensitivity,
        "meeting": {"reminder_s": settings.meeting_reminder_s, "max_s": settings.meeting_max_s,
                    "resume_s": settings.meeting_resume_s, "keep_audio": settings.meeting_keep_audio},
    }


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TTS_CHARS)


@app.post("/api/tts")
async def tts(body: SpeakRequest, request: Request) -> Response:
    """Speak an assistant reply with the local voice (Kokoro, or Piper). Returns audio/wav.
    Text is not logged."""
    origin = request.headers.get("origin")
    if origin and origin not in settings.allowed_origins:
        raise HTTPException(403, "origin not allowed")
    voice = app.state.providers.tts()
    if voice is None:
        raise HTTPException(503, "The server voice is turned off (TTS_ENGINE=browser)")
    try:
        wav = await voice.synthesize(body.text)
    except ProviderError as e:
        raise HTTPException(503, str(e)) from e
    return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.get("/api/options/{kind}")
def search_options(kind: str, q: str = Query("", max_length=100), limit: int = Query(10, ge=1, le=50)) -> list[dict]:
    """The screen's search boxes (type-ahead). The voice assistant resolves names separately,
    with stricter matching (Catalog.search)."""
    if kind not in OPTION_KINDS:
        raise HTTPException(404, f"unknown option kind {kind}")
    return [o.to_option().model_dump() for o in catalog().type_ahead(kind, q, limit)]


@app.post("/api/activities")
async def create_activity(activity: str = Form(...), files: list[UploadFile] = File(default=[])) -> dict:
    """Save from the web screen, after the user confirmed (app/activities.py)."""
    return await save_activity(app.state, settings, activity, files, source="screen")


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
        await VoiceSession(ws, settings, catalog(), app.state.providers, catalog_source=catalog,
                           recent_ids=app.state.db.recent_option_ids, learn=learn_heard_name).run()
    finally:
        app.state.sessions -= 1
    try:
        await ws.close()
    except RuntimeError:
        pass
