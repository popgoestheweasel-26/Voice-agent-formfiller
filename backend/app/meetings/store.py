"""SQLite storage for meetings, in its own database file (not the Activity database).

Transcript segments are written as soon as each one is transcribed, so a crash or a closed
browser loses at most the audio still being transcribed (and that audio is in the WAV file).
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .summarize import upgrade

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    ended_at TEXT,
    recorded_s REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    end_reason TEXT,
    summary TEXT,
    error TEXT,
    has_audio INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS segments (
    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    start_s REAL NOT NULL,
    end_s REAL NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (meeting_id, idx)
);
CREATE TABLE IF NOT EXISTS summary_parts (
    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (meeting_id, key)
);
"""
# Columns added after the first version: added to existing databases at startup.
MIGRATIONS = {"warnings": "ALTER TABLE meetings ADD COLUMN warnings TEXT"}

# recording -> transcribing -> summarizing -> done | failed;  interrupted = server stopped mid-way
ACTIVE = ("recording", "transcribing", "summarizing")
MEETING_ID = re.compile(r"^[0-9a-f]{12}$")
DUPLICATE_WITHIN_S = 1.0


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MeetingStore:
    def __init__(self, path: Path, audio_dir: Path):
        self.path = path
        self.audio_dir = audio_dir
        path.parent.mkdir(parents=True, exist_ok=True)
        audio_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(meetings)")}
            for col, sql in MIGRATIONS.items():
                if col not in cols:
                    conn.execute(sql)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # ------------------------------------------------------------- audio
    def audio_path(self, meeting_id: str, ext: str = "wav") -> Path:
        if not MEETING_ID.match(meeting_id):
            raise ValueError("bad meeting id")
        return self.audio_dir / f"{meeting_id}.{ext}"

    # ----------------------------------------------------------- meetings
    def create(self, title: str) -> str:
        meeting_id = uuid.uuid4().hex[:12]
        with self._connect() as conn:
            conn.execute("INSERT INTO meetings (id, title, created_at, status) VALUES (?, ?, ?, 'recording')",
                         (meeting_id, title.strip()[:200], now_iso()))
        return meeting_id

    def update(self, meeting_id: str, **fields: Any) -> None:
        allowed = {"title", "ended_at", "recorded_s", "status", "end_reason", "summary", "error", "has_audio", "warnings"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        for k in ("summary", "warnings"):
            if k in fields and fields[k] is not None:
                fields[k] = json.dumps(fields[k])
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._connect() as conn:
            conn.execute(f"UPDATE meetings SET {cols} WHERE id = ?", (*fields.values(), meeting_id))  # noqa: S608 - keys allowlisted

    def add_segment(self, meeting_id: str, start_s: float, end_s: float, text: str) -> int | None:
        """Saves one transcript line. Returns its index, or None if the same line was already
        saved (the same words at the same time, e.g. audio sent twice around a reconnect)."""
        with self._connect() as conn:
            dup = conn.execute("SELECT idx FROM segments WHERE meeting_id = ? AND text = ? AND ABS(start_s - ?) < ?",
                               (meeting_id, text, start_s, DUPLICATE_WITHIN_S)).fetchone()
            if dup is not None:
                return None
            row = conn.execute("SELECT COALESCE(MAX(idx), -1) + 1 FROM segments WHERE meeting_id = ?", (meeting_id,)).fetchone()
            idx = int(row[0])
            conn.execute("INSERT INTO segments (meeting_id, idx, start_s, end_s, text) VALUES (?, ?, ?, ?, ?)",
                         (meeting_id, idx, round(start_s, 2), round(end_s, 2), text))
        return idx

    def segments(self, meeting_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT idx, start_s, end_s, text FROM segments WHERE meeting_id = ? ORDER BY start_s, idx",
                                (meeting_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------- per-part summary cache
    def get_part(self, meeting_id: str, key: str) -> dict | None:
        with self._connect() as conn:
            r = conn.execute("SELECT value FROM summary_parts WHERE meeting_id = ? AND key = ?", (meeting_id, key)).fetchone()
        return json.loads(r[0]) if r else None

    def put_part(self, meeting_id: str, key: str, value: dict) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO summary_parts (meeting_id, key, value) VALUES (?, ?, ?)",
                         (meeting_id, key, json.dumps(value)))

    # ---------------------------------------------------------------- read
    def _row(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        d["summary"] = upgrade(json.loads(d["summary"])) if d.get("summary") else None
        d["warnings"] = json.loads(d["warnings"]) if d.get("warnings") else []
        d["has_audio"] = bool(d["has_audio"])
        return d

    def get(self, meeting_id: str) -> dict | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        if r is None:
            return None
        return {**self._row(r), "segments": self.segments(meeting_id)}

    def list(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT m.*, (SELECT COUNT(*) FROM segments s WHERE s.meeting_id = m.id) AS segment_count "
                "FROM meetings m ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = self._row(r)
            d["has_summary"] = d.pop("summary") is not None
            out.append(d)
        return out

    def delete(self, meeting_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM segments WHERE meeting_id = ?", (meeting_id,))
            conn.execute("DELETE FROM summary_parts WHERE meeting_id = ?", (meeting_id,))
            n = conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,)).rowcount
        for ext in ("wav", "pcm"):
            try:
                self.audio_path(meeting_id, ext).unlink(missing_ok=True)
            except ValueError:
                pass
        return n > 0

    def mark_interrupted(self) -> int:
        """At startup: meetings left mid-way by a stopped server keep their transcript."""
        with self._connect() as conn:
            return conn.execute(
                f"UPDATE meetings SET status = 'interrupted', ended_at = COALESCE(ended_at, ?) "  # noqa: S608
                f"WHERE status IN ({','.join('?' * len(ACTIVE))})", (now_iso(), *ACTIVE)).rowcount
