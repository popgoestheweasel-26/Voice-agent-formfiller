"""Sends each saved activity to the company CRM (POST CRM_URL), in the CRM's own JSON format.

Off until a CRM address is set: CRM_URL in backend/.env, or the Configuration tab (whose saved
values, app/integration/crm_config.py, override .env and take effect at once). The activity is
always saved here first; it is sent afterwards, in the background, and retried, so the screen
never waits for the CRM and nothing is lost while the CRM is down or the login token has run out.

The CRM identifies clients, deals, companies and products by its own numbers (IdFrep 7729,
IdDeal 109, IdProducts 3211). This app's lists use their own ids (cli-001, deal-001), so a
mapping file (CRM_ID_MAP, default data/crm_ids.json, also edited by the Configuration tab)
links the two. Nothing is guessed: an activity whose client, deal, companies or research have
no CRM id is held, with a message naming what is missing, and is sent once the mapping is added.
Options whose own id is already a CRM number (a list loaded from the CRM) need no mapping.

Status of every activity: GET /api/crm/status. The exact JSON that is (or would be) sent for
one activity, without the secret headers: GET /api/crm/preview/{activity_id}.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("crm")

BACKOFF_S = [30, 120, 600, 1800, 7200, 21600]   # CRM down or slow: try again after these
GIVE_UP_AFTER_S = 3 * 24 * 3600                 # then mark failed (POST /api/crm/retry starts again)
HELD_RECHECK_S = 900                            # held (missing id / login refused): look again every 15 min
IDLE_CHECK_S = 5.0
MAX_RESPONSE_CHARS = 2000
MEETING_TYPES = {"Meeting In-Person": "In-Person", "Meeting Online": "Online"}
SINGULAR = {"clients": "client", "deals": "deal", "companies": "company", "research": "research item"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS crm_outbox (
    activity_id  TEXT PRIMARY KEY,
    status       TEXT NOT NULL,              -- pending, sent, held, failed
    attempts     INTEGER NOT NULL DEFAULT 0,
    next_try     REAL NOT NULL,
    first_try    REAL,
    last_error   TEXT,
    warning      TEXT,
    crm_response TEXT,
    queued_at    TEXT NOT NULL,
    sent_at      TEXT
);
CREATE INDEX IF NOT EXISTS crm_outbox_due ON crm_outbox (status, next_try);
"""


class Held(Exception):
    """The activity cannot be sent until a person fixes something (it is not a network error)."""


def config_problem(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "CRM_URL must be a full address, e.g. https://crm.yourcompany.com/services/activities"
    if parts.scheme == "http" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        return "CRM_URL must use https (the request carries the CRM login token)"
    return None


def next_delay(attempts: int) -> float:
    return BACKOFF_S[min(attempts - 1, len(BACKOFF_S) - 1)]


# ------------------------------------------------------------------------------- ids
class IdMap:
    """The mapping file, read again whenever it changes (no restart needed after editing it)."""

    def __init__(self, path: Path):
        self.path = path
        self._mtime: float | None = None
        self._data: dict[str, dict[str, Any]] = {}

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._mtime, self._data = None, {}
            return self._data
        if mtime != self._mtime:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise Held(f"the CRM id file {self.path} cannot be read: {e}") from e
            self._data = {k: v for k, v in raw.items() if isinstance(v, dict)}
            self._mtime = mtime
        return self._data

    # -------------------------------------------------------------- edits (Configuration tab)
    def entries(self, kind: str) -> dict[str, Any]:
        try:
            return dict(self._load().get(kind, {}))
        except Held:
            return {}

    def problem(self) -> str | None:
        try:
            self._load()
        except Held as e:
            return str(e)
        return None

    def put(self, kind: str, option_id: str, value: Any, name: str | None = None) -> None:
        """Set (value) or remove (value None) one option's CRM id, keeping the rest of the file."""
        with _ID_FILE_LOCK:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            except (OSError, ValueError) as e:
                raise ValueError(f"{self.path.name} cannot be read ({e}): correct or delete it first") from e
            if not isinstance(raw, dict):
                raise ValueError(f"{self.path.name} is not a JSON object: correct or delete it first")
            raw.setdefault("_help", "CRM ids for the app's list options. Edited by the Configuration tab; "
                                    "see crm_ids.example.json for the format.")
            section = raw.setdefault(kind, {})
            names = raw.setdefault("_names", {})
            if value is None:
                section.pop(option_id, None)
                names.pop(option_id, None)
            else:
                section[option_id] = value
                if name:
                    names[option_id] = name
            write_private(self.path, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
            self._mtime = None                       # read it again next time

    def _missing(self, kind: str, option: dict) -> Held:
        what = SINGULAR.get(kind, kind)
        if str(option.get("id", "")).startswith("free:"):
            return Held(f"{what} '{option.get('label')}' was typed, not chosen from the list, so it has no CRM record")
        return Held(f"no CRM id for {what} '{option.get('label')}' ({option.get('id')}): add it in the "
                    f"Configuration tab (or {self.path.name})")

    def one(self, kind: str, option: dict) -> int | str:
        oid = str(option.get("id", ""))
        if oid.isdigit():
            return int(oid)
        value = self._load().get(kind, {}).get(oid)
        if value is None or isinstance(value, (dict, list)):
            raise self._missing(kind, option)
        return int(value) if str(value).isdigit() else value

    def client(self, option: dict) -> tuple[str, str]:
        """(IdFrep, IdComprep): a fund client is an IdFrep, a company executive an IdComprep."""
        oid = str(option.get("id", ""))
        imported = re.fullmatch(r"crm-(frep|comprep)-(\d+)", oid)   # from the CRM's own client list
        if imported:
            return (imported[2], "") if imported[1] == "frep" else ("", imported[2])
        if oid.isdigit():
            fund = (option.get("sublabel") or "").strip().lower() == "fund client"
            return (oid, "") if fund else ("", oid)
        value = self._load().get("clients", {}).get(oid)
        if isinstance(value, (str, int)) and str(value):
            return str(value), ""
        if isinstance(value, dict):
            frep, comprep = str(value.get("IdFrep") or ""), str(value.get("IdComprep") or "")
            if frep or comprep:
                return frep, comprep
        raise self._missing("clients", option)


_ID_FILE_LOCK = threading.Lock()


def write_private(path: Path, text: str) -> None:
    """Write a file whole (a crash never leaves half of it), readable only by this service on Linux."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


# ------------------------------------------------------------------------------- payload
def _local(created_at: str) -> str:
    """createdDt as the CRM's example shows it: local time, no time zone ("2026-12-28T16:59:00.4")."""
    dt = datetime.fromisoformat(created_at).astimezone().replace(tzinfo=None)
    return dt.isoformat(timespec="milliseconds").rstrip("0").rstrip(".")


def build_payload(activity: dict, ids: IdMap, *, uuqid: str, is_potential: bool,
                  files_dir: Path | None, send_files: bool) -> tuple[dict, str | None]:
    """The CRM's JSON for one saved activity, and a warning (or None). Raises Held when a value
    the CRM needs is missing: nothing is filled in by guesswork."""
    if not activity.get("fund_client"):
        raise Held("no Fund Client / Company Exec chosen")
    if not activity.get("activity_format"):
        raise Held("no Activity Format chosen")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", activity.get("date") or ""):
        raise Held("no date given")
    if not re.fullmatch(r"\d{2}:\d{2}", activity.get("time") or ""):
        raise Held("no time given")
    frep, comprep = ids.client(activity["fund_client"])
    deal = activity.get("deal")
    deal_id = ids.one("deals", deal) if deal else 0
    deal_name = deal["label"] if deal else ""
    fmt = activity["activity_format"]

    payload: dict[str, Any] = {
        "IdActivity": 0,
        "IdFrep": frep,
        "IdComprep": comprep,
        "Topic": activity.get("topic") or "",
        "ActivityType": fmt,
        "Date": f"{activity['date']}T00:00:00",
        "ActivityTime": f"{activity['time']}:00",
        "Note": activity.get("notes_html") or "",
        "MeetingType": MEETING_TYPES.get(fmt, ""),
        "Location": "",
        "IsPotential": is_potential,
        "IdRms": [],
        "IdProducts": [ids.one("research", r) for r in activity.get("research") or []],
        "IdCompanies": [ids.one("companies", c) for c in activity.get("companies") or []],
        "uuqid": uuqid,
        "createdDt": _local(activity["created_at"]),
        "IdDeal": deal_id,
        "IdDealsManage": deal_id,
        "deal": deal_name,
        "Deal": deal_name,
        "Filename": "",
        "filePath": "",
        "FileBase64": "",
    }
    warning = None
    names = activity.get("files") or []
    if names and send_files and files_dir is not None:
        first = files_dir / names[0]
        if first.is_file():
            payload["Filename"] = names[0]
            payload["FileBase64"] = base64.b64encode(first.read_bytes()).decode("ascii")
        if len(names) > 1:
            warning = f"the CRM takes one file per activity: sent {names[0]}, not {', '.join(names[1:])}"
    elif names and not send_files:
        warning = "attachments are not sent (CRM_SEND_FILES=false)"
    return payload, warning


def preview_of(payload: dict) -> dict:
    """The payload as shown in the preview: a long file is cut short."""
    out = dict(payload)
    if len(out.get("FileBase64") or "") > 80:
        out["FileBase64"] = out["FileBase64"][:60] + f"... ({len(payload['FileBase64'])} characters)"
    return out


# ------------------------------------------------------------------------------- outbox + sender
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class CrmSender:
    """config() gives the connection values in force now (CrmConfigStore.current): a change made
    in the Configuration tab applies to the next request, without a restart."""

    def __init__(self, db_path: Path, upload_dir: Path, settings: Any, get_activity: Any,
                 config: Callable[[], Any]):
        self.db_path, self.upload_dir, self.settings = db_path, upload_dir, settings
        self.get_activity = get_activity          # activity id -> the saved activity (db.get_activity)
        self.config = config
        self.ids = IdMap(settings.crm_id_map)
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            # A restart is the moment a new token or id file takes effect: look at held ones now.
            conn.execute("UPDATE crm_outbox SET next_try = 0 WHERE status = 'held'")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # -------------------------------------------------------------- queue
    def enqueue(self, activity_id: str) -> None:
        """Called after an activity is saved. Never raises: the save has already succeeded.
        While sending is off, nothing is queued (turning it on does not send older activities)."""
        try:
            if self.config().problem() is not None:
                return
            with self._connect() as conn:
                conn.execute("INSERT OR IGNORE INTO crm_outbox (activity_id, status, next_try, queued_at) "
                             "VALUES (?, 'pending', 0, ?)", (activity_id, _now_iso()))
            self.wake()
        except Exception:  # noqa: BLE001
            log.exception("could not queue activity %s for the CRM", activity_id)

    def wake(self) -> None:
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    def recheck_held(self) -> None:
        """A setting or a CRM id changed: look at the held activities again now."""
        with self._connect() as conn:
            conn.execute("UPDATE crm_outbox SET next_try = 0 WHERE status = 'held'")
        self.wake()

    def retry(self) -> int:
        """Send held and failed activities again (after fixing the token or the id file)."""
        with self._connect() as conn:
            n = conn.execute("UPDATE crm_outbox SET status = 'pending', next_try = 0, attempts = 0, first_try = NULL "
                             "WHERE status IN ('held', 'failed')").rowcount
        self.wake()
        return n

    def status(self, limit: int = 20) -> dict:
        with self._connect() as conn:
            counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM crm_outbox GROUP BY status")}
            rows = conn.execute("SELECT activity_id, status, attempts, last_error, warning, crm_response, queued_at, sent_at "
                                "FROM crm_outbox ORDER BY queued_at DESC, rowid DESC LIMIT ?", (limit,)).fetchall()
        cfg = self.config()
        return {"enabled": cfg.problem() is None, "problem": cfg.problem(), "url": cfg.url,
                **{s: counts.get(s, 0) for s in ("pending", "sent", "held", "failed")},
                "recent": [dict(r) for r in rows]}

    def one(self, activity_id: str) -> dict | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM crm_outbox WHERE activity_id = ?", (activity_id,)).fetchone()
        return dict(r) if r else None

    def _due(self, now: float) -> list[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM crm_outbox WHERE status IN ('pending', 'held') AND next_try <= ? "
                                "ORDER BY queued_at, rowid LIMIT 20", (now,)).fetchall()

    def _mark(self, activity_id: str, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._connect() as conn:
            conn.execute(f"UPDATE crm_outbox SET {cols} WHERE activity_id = ?", (*fields.values(), activity_id))

    # -------------------------------------------------------------- payload
    def payload_for(self, activity_id: str) -> tuple[dict, str | None]:
        activity = self.get_activity(activity_id)
        if activity is None:
            raise Held("the activity no longer exists")
        c = self.config()
        return build_payload(activity, self.ids, uuqid=c.uuqid, is_potential=c.is_potential,
                             files_dir=self.upload_dir / activity_id, send_files=c.send_files)

    def headers(self, c: Any = None) -> dict[str, str]:
        c = c or self.config()
        h = {"Accept": "application/json", "Content-Type": "application/json",
             "User-Agent": "ActivityAssistant-CRM/1"}
        for name, value in (("ClientAccessKey", c.client_access_key), ("X-Api-Key", c.api_key),
                            ("RegID", c.reg_id), ("UUQID", c.uuqid)):
            if value:
                h[name] = value
        if c.bearer_token:
            h["Authorization"] = f"Bearer {c.bearer_token}"
        return h

    # -------------------------------------------------------------- sending
    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        async with httpx.AsyncClient(timeout=self.settings.crm_timeout_s, follow_redirects=False) as client:
            while True:
                try:
                    await self.deliver_due(client)
                except Exception:  # noqa: BLE001
                    log.exception("CRM sender error")
                try:
                    await asyncio.wait_for(self._wake.wait(), IDLE_CHECK_S)
                except asyncio.TimeoutError:
                    pass
                self._wake.clear()

    async def deliver_due(self, client: httpx.AsyncClient) -> int:
        if self.config().problem() is not None:       # off, or no valid address: keep them waiting
            return 0
        sent = 0
        for row in await asyncio.to_thread(self._due, time.time()):
            if await self._deliver(client, row):
                sent += 1
        return sent

    async def _deliver(self, client: httpx.AsyncClient, row: sqlite3.Row) -> bool:
        aid, now = row["activity_id"], time.time()
        try:
            payload, warning = await asyncio.to_thread(self.payload_for, aid)
        except Held as e:
            await asyncio.to_thread(self._mark, aid, status="held", last_error=str(e), next_try=now + HELD_RECHECK_S)
            log.warning("CRM: activity %s held: %s", aid, e)
            return False
        attempts = row["attempts"] + 1
        first_try = row["first_try"] or now
        cfg = self.config()
        if cfg.problem() is not None:                  # turned off a moment ago
            return False
        try:
            r = await client.post(cfg.url, json=payload, headers=self.headers(cfg))
        except httpx.HTTPError as e:
            return await self._retry(aid, attempts, first_try, f"{type(e).__name__}: could not reach the CRM")
        body = r.text[:MAX_RESPONSE_CHARS]
        if 200 <= r.status_code < 300:
            refused = _refused_in_body(r)
            if refused:
                await asyncio.to_thread(self._mark, aid, status="failed", attempts=attempts, first_try=first_try,
                                        last_error=f"the CRM answered {r.status_code} but refused it: {refused}",
                                        crm_response=body)
                return False
            await asyncio.to_thread(self._mark, aid, status="sent", attempts=attempts, first_try=first_try,
                                    last_error=None, warning=warning, crm_response=body, sent_at=_now_iso())
            log.info("CRM: activity %s sent (HTTP %d)", aid, r.status_code)
            return True
        if r.status_code in (401, 403):
            await asyncio.to_thread(self._mark, aid, status="held", attempts=attempts, first_try=first_try,
                                    next_try=now + HELD_RECHECK_S, crm_response=body,
                                    last_error=f"HTTP {r.status_code}: the CRM refused the login. Put a new Bearer token "
                                               "(and keys) in the Configuration tab (or CRM_BEARER_TOKEN in "
                                               "backend/.env); held activities are then sent again")
            return False
        if r.status_code in (408, 425, 429) or r.status_code >= 500:
            return await self._retry(aid, attempts, first_try, f"HTTP {r.status_code}: {body[:200]}")
        await asyncio.to_thread(self._mark, aid, status="failed", attempts=attempts, first_try=first_try,
                                last_error=f"HTTP {r.status_code}: the CRM rejected the activity: {body[:300]}",
                                crm_response=body)
        log.warning("CRM: activity %s rejected (HTTP %d)", aid, r.status_code)
        return False

    async def _retry(self, aid: str, attempts: int, first_try: float, error: str) -> bool:
        now = time.time()
        if now - first_try >= GIVE_UP_AFTER_S:
            await asyncio.to_thread(self._mark, aid, status="failed", attempts=attempts, first_try=first_try, last_error=error)
        else:
            await asyncio.to_thread(self._mark, aid, status="pending", attempts=attempts, first_try=first_try,
                                    next_try=now + next_delay(attempts), last_error=error)
        log.info("CRM: activity %s attempt %d failed (%s)", aid, attempts, error)
        return False


def _refused_in_body(r: httpx.Response) -> str | None:
    """Some APIs answer 200 with {"success": false, "message": ...}: that is not a save."""
    try:
        j = r.json()
    except ValueError:
        return None
    if not isinstance(j, dict):
        return None
    for key in ("success", "Success", "isSuccess", "IsSuccess", "status", "Status"):
        if j.get(key) is False or (isinstance(j.get(key), str) and j[key].lower() in ("false", "fail", "failed", "error")):
            return str(j.get("message") or j.get("Message") or j.get("error") or j)[:300]
    return None


# ------------------------------------------------------------------------------- endpoints
router = APIRouter(prefix="/api/crm")


def _sender(request: Request) -> CrmSender:
    sender = getattr(request.app.state, "crm", None)
    if sender is None:
        raise HTTPException(503, "the CRM sender is not running")
    return sender


@router.get("/status")
def crm_status(request: Request, limit: int = 20) -> dict:
    return _sender(request).status(max(1, min(limit, 100)))


@router.get("/preview/{activity_id}")
def crm_preview(activity_id: str, request: Request) -> dict:
    """The JSON that is (or would be) POSTed for this activity. The secret headers are not shown."""
    sender = _sender(request)
    try:
        payload, warning = sender.payload_for(activity_id)
    except Held as e:
        raise HTTPException(409, f"not sendable yet: {e}") from e
    return {"url": sender.config().url, "headers": sorted(sender.headers()), "warning": warning,
            "body": preview_of(payload), "delivery": sender.one(activity_id)}


@router.post("/retry")
def crm_retry(request: Request) -> dict:
    return {"requeued": _sender(request).retry()}
