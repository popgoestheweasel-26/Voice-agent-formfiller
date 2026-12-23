"""Runtime configuration, read from environment variables (and backend/.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else BACKEND_DIR / p


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str | None
    live_model: str
    api_version: str
    voice_name: str
    allowed_origins: list[str]
    database_path: Path
    upload_dir: Path
    strict_validation: bool


@lru_cache
def get_settings() -> Settings:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key in ("", "your_api_key"):
        key = None
    origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    return Settings(
        gemini_api_key=key,
        live_model=os.getenv("GEMINI_LIVE_MODEL", "gemini-live-1"),
        api_version=os.getenv("GEMINI_API_VERSION", "v1beta"),
        voice_name=os.getenv("GEMINI_VOICE", "Kore"),
        allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
        database_path=_path(os.getenv("DATABASE_PATH", "data/activity.db")),
        upload_dir=_path(os.getenv("UPLOAD_DIR", "data/uploads")),
        # Off for now: the form accepts any input. Set STRICT_VALIDATION=true to require
        # catalog options, a known Activity Format and the required fields again.
        strict_validation=os.getenv("STRICT_VALIDATION", "false").strip().lower() in ("1", "true", "yes", "on"),
    )
