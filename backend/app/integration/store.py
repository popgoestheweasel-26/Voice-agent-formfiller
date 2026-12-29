"""SQLite tables of the integration channel, kept in the activity database (so they are backed up
with it): numbered events, their webhook deliveries, and Idempotency-Key records."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
    event_seq INTEGER PRIMARY KEY REFERENCES events(seq) ON DELETE CASCADE,
    status TEXT NOT NULL,              -- pending | delivered | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL,            -- unix time of the next attempt
    first_try REAL NOT NULL,
    last_error TEXT,
    delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_deliveries_due ON deliveries(status, next_try);
CREATE TABLE IF NOT EXISTS idempotency (
    client TEXT NOT NULL,
    key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    response TEXT,                     -- NULL while the request is being handled
    PRIMARY KEY (client, key)
);
"""

# Events that are only sent as webhooks, never listed in the feed.
WEBHOOK_ONLY = ("ping",)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class IntegrationStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @staticmethod
    def _event(r: sqlite3.Row) -> dict:
        return {"seq": r["seq"], "id": r["id"], "type": r["type"], "created_at": r["created_at"],
                "data": json.loads(r["data"])}

    # ---------------------------------------------------------------- events
    def add_event(self, type_: str, data: dict, deliver: bool) -> dict:
        event_id = "evt_" + uuid.uuid4().hex[:16]
        created = _now_iso()
        with self._connect() as conn:
            cur = conn.execute("INSERT INTO events (id, type, created_at, data) VALUES (?, ?, ?, ?)",
                               (event_id, type_, created, json.dumps(data)))
            seq = cur.lastrowid
            if deliver:
                now = time.time()
                conn.execute("INSERT INTO deliveries (event_seq, status, next_try, first_try) VALUES (?, 'pending', ?, ?)",
                             (seq, now, now))
        return {"seq": seq, "id": event_id, "type": type_, "created_at": created, "data": data}

    def events_after(self, after: int, limit: int, types: list[str] | None = None) -> list[dict]:
        sql = f"SELECT * FROM events WHERE seq > ? AND type NOT IN ({','.join('?' * len(WEBHOOK_ONLY))})"
        args: list[Any] = [after, *WEBHOOK_ONLY]
        if types:
            sql += f" AND type IN ({','.join('?' * len(types))})"
            args += types
        sql += " ORDER BY seq LIMIT ?"
        args.append(limit)
        with self._connect() as conn:
            return [self._event(r) for r in conn.execute(sql, args).fetchall()]

    def last_seq(self) -> int:
        with self._connect() as conn:
            r = conn.execute("SELECT MAX(seq) AS m FROM events").fetchone()
        return int(r["m"] or 0)

    # ---------------------------------------------------------------- webhook deliveries
    def due_deliveries(self, now: float, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT e.*, d.attempts, d.first_try FROM deliveries d JOIN events e ON e.seq = d.event_seq "
                "WHERE d.status = 'pending' AND d.next_try <= ? ORDER BY e.seq LIMIT ?", (now, limit)).fetchall()
        return [{**self._event(r), "attempts": r["attempts"], "first_try": r["first_try"]} for r in rows]

    def mark_delivered(self, seq: int, attempts: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE deliveries SET status = 'delivered', attempts = ?, delivered_at = ?, last_error = NULL "
                         "WHERE event_seq = ?", (attempts, _now_iso(), seq))

    def mark_retry(self, seq: int, attempts: int, next_try: float, error: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE deliveries SET attempts = ?, next_try = ?, last_error = ? WHERE event_seq = ?",
                         (attempts, next_try, error[:300], seq))

    def mark_failed(self, seq: int, attempts: int, error: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE deliveries SET status = 'failed', attempts = ?, last_error = ? WHERE event_seq = ?",
                         (attempts, error[:300], seq))

    def requeue_failed(self) -> int:
        now = time.time()
        with self._connect() as conn:
            return conn.execute("UPDATE deliveries SET status = 'pending', next_try = ?, first_try = ? "
                                "WHERE status = 'failed'", (now, now)).rowcount

    def delivery_stats(self) -> dict:
        with self._connect() as conn:
            counts = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM deliveries GROUP BY status").fetchall()}
            last = conn.execute("SELECT last_error FROM deliveries WHERE last_error IS NOT NULL "
                                "ORDER BY event_seq DESC LIMIT 1").fetchone()
        return {"pending": counts.get("pending", 0), "delivered": counts.get("delivered", 0),
                "failed": counts.get("failed", 0), "last_error": last["last_error"] if last else None}

    # ---------------------------------------------------------------- Idempotency-Key
    def reserve(self, client: str, key: str) -> tuple[str, dict | None]:
        """("new", None): go ahead. ("replay", response): already done. ("busy", None): in progress."""
        with self._connect() as conn:
            inserted = conn.execute("INSERT OR IGNORE INTO idempotency (client, key, created_at) VALUES (?, ?, ?)",
                                    (client, key, _now_iso())).rowcount
            if inserted:
                return "new", None
            r = conn.execute("SELECT response FROM idempotency WHERE client = ? AND key = ?", (client, key)).fetchone()
        if r is None or r["response"] is None:
            return "busy", None
        return "replay", json.loads(r["response"])

    def finish(self, client: str, key: str, response: dict) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE idempotency SET response = ? WHERE client = ? AND key = ?",
                         (json.dumps(response), client, key))

    def release(self, client: str, key: str) -> None:
        """The request failed: the same key may be used again."""
        with self._connect() as conn:
            conn.execute("DELETE FROM idempotency WHERE client = ? AND key = ? AND response IS NULL", (client, key))

    # ---------------------------------------------------------------- housekeeping
    def cleanup(self, retention_days: int) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
        with self._connect() as conn:
            n = conn.execute("DELETE FROM events WHERE created_at < ? AND seq NOT IN "
                             "(SELECT event_seq FROM deliveries WHERE status = 'pending')", (cutoff,)).rowcount
            conn.execute("DELETE FROM idempotency WHERE created_at < ?", (cutoff,))
        return n
