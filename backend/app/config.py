"""Runtime configuration, read from environment variables (and backend/.env).

Everything runs on this computer: faster-whisper (speech-to-text), Ollama (understanding)
and Piper (speech output). No API key or internet connection is needed after the one-time
model download.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else BACKEND_DIR / p


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _choice(name: str, options: tuple[str, ...], default: str) -> str:
    v = os.getenv(name, default).strip().lower()
    return v if v in options else default


def is_loopback_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in LOOPBACK_HOSTS


@dataclass(frozen=True)
class Settings:
    # Speech-to-text (faster-whisper)
    whisper_model: str              # tiny | base | small | medium (or a local path)
    whisper_device: str             # auto | cpu | cuda
    whisper_compute_type: str       # int8 (CPU), float16 (GPU), ...
    whisper_model_dir: Path
    whisper_language: str | None    # e.g. "en"; None = auto-detect
    whisper_preload: bool
    whisper_name_hints: bool        # give Whisper the client/company names to expect
    # Language model (Ollama, localhost only)
    ollama_base_url: str
    ollama_model: str
    ollama_timeout_s: float
    ollama_keep_alive: str
    ollama_num_ctx: int
    # Speech output
    tts_engine: str                 # piper | browser
    piper_voice: str                # e.g. en_US-lessac-medium
    piper_voice_dir: Path
    piper_length_scale: float       # >1 slower, <1 faster
    piper_preload: bool
    # App
    allowed_origins: list[str]
    database_path: Path
    upload_dir: Path
    strict_validation: bool
    max_sessions: int
    max_utterance_s: int
    end_silence_ms: int
    barge_in_sensitivity: str       # off | low | normal | high: talking over the assistant
    # Meeting recorder (separate from the Activity form: own database and audio folder)
    meetings_database_path: Path
    meetings_dir: Path
    # Meetings use the form assistant's Whisper and Ollama models and context size: one copy
    # of each model in memory, and Ollama never reloads when switching between the two.
    meeting_reminder_s: float       # beep + "continue recording?" every this many seconds (15 min)
    meeting_max_s: float            # safety cap: a forgotten recording stops here (8 h)
    meeting_resume_s: float         # a dropped connection / reloaded page can resume within this
    meeting_keep_audio: bool
    meeting_live_summary: bool      # summarise finished parts while the meeting is still recorded
    meeting_llm_timeout_s: float
    max_meeting_sessions: int


@lru_cache
def get_settings() -> Settings:
    origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    language = os.getenv("WHISPER_LANGUAGE", "en").strip() or None
    tts = os.getenv("TTS_ENGINE", "piper").strip().lower()
    try:
        length_scale = min(max(float(os.getenv("PIPER_LENGTH_SCALE", "1.0")), 0.5), 2.0)
    except ValueError:
        length_scale = 1.0
    return Settings(
        whisper_model=os.getenv("WHISPER_MODEL", "small"),
        whisper_device=os.getenv("WHISPER_DEVICE", "auto"),
        whisper_compute_type=os.getenv("WHISPER_COMPUTE_TYPE", "int8"),
        whisper_model_dir=_path(os.getenv("WHISPER_MODEL_DIR", "models")),
        whisper_language=None if language == "auto" else language,
        whisper_preload=_bool("WHISPER_PRELOAD", True),
        whisper_name_hints=_bool("WHISPER_NAME_HINTS", True),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
        ollama_timeout_s=float(os.getenv("OLLAMA_TIMEOUT_S", "120")),
        ollama_keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "30m"),
        ollama_num_ctx=_int("OLLAMA_NUM_CTX", 4096),
        tts_engine=tts if tts in ("piper", "browser") else "piper",
        piper_voice=os.getenv("PIPER_VOICE", "en_US-lessac-medium").strip(),
        piper_voice_dir=_path(os.getenv("PIPER_VOICE_DIR", "models/piper")),
        piper_length_scale=length_scale,
        piper_preload=_bool("PIPER_PRELOAD", True),
        allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
        database_path=_path(os.getenv("DATABASE_PATH", "data/activity.db")),
        upload_dir=_path(os.getenv("UPLOAD_DIR", "data/uploads")),
        # Default: no input restrictions (any text in every field; nothing blocks saving except
        # the file limit). STRICT_VALIDATION=true allows only list options and enforces
        # required fields.
        strict_validation=_bool("STRICT_VALIDATION", False),
        max_sessions=_int("MAX_VOICE_SESSIONS", 4),
        max_utterance_s=_int("MAX_UTTERANCE_SECONDS", 30),
        end_silence_ms=_int("END_SILENCE_MS", 800),
        barge_in_sensitivity=_choice("BARGE_IN_SENSITIVITY", ("off", "low", "normal", "high"), "normal"),
        meetings_database_path=_path(os.getenv("MEETINGS_DATABASE_PATH", "data/meetings.db")),
        meetings_dir=_path(os.getenv("MEETINGS_DIR", "data/meetings")),
        meeting_reminder_s=max(_float("MEETING_REMINDER_MINUTES", 15.0), 0.01) * 60,
        meeting_max_s=max(_float("MEETING_MAX_MINUTES", 480.0), 0.01) * 60,
        meeting_resume_s=max(_float("MEETING_RESUME_SECONDS", 180.0), 1.0),
        meeting_keep_audio=_bool("MEETING_KEEP_AUDIO", True),
        meeting_live_summary=_bool("MEETING_LIVE_SUMMARY", True),
        meeting_llm_timeout_s=_float("MEETING_LLM_TIMEOUT_S", 900.0),
        max_meeting_sessions=_int("MAX_MEETING_SESSIONS", 2),
    )
