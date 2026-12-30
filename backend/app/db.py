"""SQLite storage: the option catalog and saved activities."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .catalog import Catalog, CatalogOption, normalize
from .seed import SEED_OPTIONS

# Clients loaded from the CRM's own list: the id carries the CRM number and its kind.
IMPORTED_CLIENT_PREFIXES = ("crm-frep-", "crm-comprep-")

SCHEMA = """
CREATE TABLE IF NOT EXISTS options (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    sublabel TEXT,
    aliases TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_options_kind ON options(kind);
-- How the voice assistant heard a name the person then chose from the list: next time the same
-- heard name means that option. Kept apart from the options (the records are never changed).
CREATE TABLE IF NOT EXISTS learned_names (
    kind TEXT NOT NULL,
    heard TEXT NOT NULL,
    option_id TEXT NOT NULL,
    times INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, heard)
);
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

    def load_catalog(self, hide_demo_clients: bool = False) -> Catalog:
        """hide_demo_clients: once the CRM's own client list is loaded (crm-frep-/crm-comprep-
        options), the demo clients are left out of the lists (they stay in the database)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT id, kind, label, sublabel, aliases FROM options").fetchall()
            learned: dict[str, list[str]] = {}
            for r in conn.execute("SELECT heard, option_id FROM learned_names ORDER BY updated_at"):
                learned.setdefault(r["option_id"], []).append(r["heard"])
        if hide_demo_clients and any(r["id"].startswith(IMPORTED_CLIENT_PREFIXES) for r in rows):
            rows = [r for r in rows if r["kind"] != "clients" or r["id"].startswith("crm-")]
        return Catalog(
            CatalogOption(r["id"], r["kind"], r["label"], r["sublabel"],
                          tuple(json.loads(r["aliases"])) + tuple(learned.get(r["id"], ())))
            for r in rows
        )

    # ------------------------------------------------------------ learned names
    def learn_name(self, kind: str, heard: str, option_id: str) -> None:
        """Remember that `heard` (as the assistant heard it) meant `option_id`. The same heard
        name chosen as something else later replaces it: the latest choice counts."""
        key = normalize(heard)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO learned_names (kind, heard, option_id, times, updated_at) VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(kind, heard) DO UPDATE SET times = CASE WHEN option_id = excluded.option_id "
                "THEN times + 1 ELSE 1 END, option_id = excluded.option_id, updated_at = excluded.updated_at",
                (kind, key, option_id, now))

    def learned_names(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT l.kind, l.heard, l.option_id, l.times, l.updated_at, o.label, o.sublabel FROM learned_names l "
                "LEFT JOIN options o ON o.id = l.option_id ORDER BY l.updated_at DESC").fetchall()
        return [dict(r) for r in rows]

    def forget_name(self, kind: str, heard: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM learned_names WHERE kind = ? AND heard = ?",
                                (kind, normalize(heard))).rowcount > 0

    def replace_imported_clients(self, rows: list[tuple[str, str, str | None]], keep: set[str] | frozenset = frozenset()) -> dict:
        """Make the clients loaded from the CRM's lists exactly `rows` ((id, label, sublabel)),
        plus `keep` (what a list that could not be read gave last time, left as it is): new ones
        are added, changed names updated, the others removed. One transaction: the lists never
        show half of an update."""
        with self._connect() as conn:
            old = {r["id"]: (r["label"], r["sublabel"]) for r in conn.execute(
                "SELECT id, label, sublabel FROM options WHERE kind = 'clients' AND (id LIKE 'crm-frep-%' OR id LIKE 'crm-comprep-%')")}
            new = {i: (l, s) for i, l, s in rows}
            added = [i for i in new if i not in old]
            changed = [i for i in new if i in old and old[i] != new[i]]
            removed = [i for i in old if i not in new and i not in keep]
            conn.executemany("INSERT INTO options (id, kind, label, sublabel, aliases) VALUES (?, 'clients', ?, ?, '[]') "
                             "ON CONFLICT(id) DO UPDATE SET label = excluded.label, sublabel = excluded.sublabel",
                             [(i, *new[i]) for i in added + changed])
            conn.executemany("DELETE FROM options WHERE id = ?", [(i,) for i in removed])
        return {"added": len(added), "updated": len(changed), "removed": len(removed),
                "total": len(new) + len([i for i in keep if i in old])}

    def count_imported_clients(self) -> dict[str, int]:
        """Clients loaded from the CRM's lists: {"total", "fund", "exec"}."""
        with self._connect() as conn:
            fund = conn.execute("SELECT COUNT(*) FROM options WHERE kind = 'clients' AND id LIKE 'crm-frep-%'").fetchone()[0]
            execs = conn.execute("SELECT COUNT(*) FROM options WHERE kind = 'clients' AND id LIKE 'crm-comprep-%'").fetchone()[0]
        return {"total": fund + execs, "fund": fund, "exec": execs}

    # Options added, renamed or removed on the Configuration tab (CRM records). Only a person
    # does this, on that tab; the voice assistant has no way to change the lists.
    def add_option(self, option_id: str, kind: str, label: str, sublabel: str | None) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO options (id, kind, label, sublabel, aliases) VALUES (?, ?, ?, ?, '[]')",
                         (option_id, kind, label, sublabel))

    def update_option(self, option_id: str, label: str, sublabel: str | None) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE options SET label = ?, sublabel = ? WHERE id = ?", (label, sublabel, option_id))

    def delete_option(self, option_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM options WHERE id = ?", (option_id,))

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
        return [self._activity(r) for r in rows]

    def recent_option_ids(self, activities: int = 30) -> list[str]:
        """The clients, then deals and companies, of the latest saved activities, most recent
        first: the names most likely to be said again (Whisper is told to expect them)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM activities ORDER BY created_at DESC LIMIT ?",
                                (activities,)).fetchall()
        clients: list[str] = []
        others: list[str] = []
        for r in rows:
            try:
                p = json.loads(r["payload"])
            except ValueError:
                continue
            for key, into in (("fund_client", clients), ("deal", others)):
                if isinstance(p.get(key), dict) and isinstance(p[key].get("id"), str):
                    into.append(p[key]["id"])
            for o in p.get("companies") or []:
                if isinstance(o, dict) and isinstance(o.get("id"), str):
                    others.append(o["id"])
        return list(dict.fromkeys(clients + others))

    def get_activity(self, activity_id: str) -> dict | None:
        with self._connect() as conn:
            r = conn.execute("SELECT id, created_at, payload, files FROM activities WHERE id = ?",
                             (activity_id,)).fetchone()
        return self._activity(r) if r else None

    @staticmethod
    def _activity(r: sqlite3.Row) -> dict:
        return {"id": r["id"], "created_at": r["created_at"], **json.loads(r["payload"]), "files": json.loads(r["files"])}
