"""SQLite storage: the option catalog and saved activities."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .catalog import Catalog, CatalogOption
from .seed import SEED_OPTIONS

SCHEMA = """
CREATE TABLE IF NOT EXISTS options (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    sublabel TEXT,
    aliases TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_options_kind ON options(kind);
CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    transcription TEXT NOT NULL DEFAULT '',
    files TEXT NOT NULL DEFAULT '[]'
);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            # Demo catalog: add any seed rows that are missing (existing rows are untouched).
            conn.executemany(
                "INSERT OR IGNORE INTO options (id, kind, label, sublabel, aliases) VALUES (?, ?, ?, ?, ?)",
                [(i, k, l, s, json.dumps(a)) for i, k, l, s, a in SEED_OPTIONS],
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def load_catalog(self) -> Catalog:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, kind, label, sublabel, aliases FROM options").fetchall()
        return Catalog(
            CatalogOption(r["id"], r["kind"], r["label"], r["sublabel"], tuple(json.loads(r["aliases"])))
            for r in rows
        )

    def save_activity(self, payload: dict, transcription: str, files: list[str]) -> dict:
        activity_id = uuid.uuid4().hex[:12]
        created = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO activities (id, created_at, payload, transcription, files) VALUES (?, ?, ?, ?, ?)",
                (activity_id, created, json.dumps(payload), transcription, json.dumps(files)),
            )
        return {"id": activity_id, "created_at": created}

    def list_activities(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, payload, files FROM activities ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": r["id"], "created_at": r["created_at"], **json.loads(r["payload"]), "files": json.loads(r["files"])}
            for r in rows
        ]
