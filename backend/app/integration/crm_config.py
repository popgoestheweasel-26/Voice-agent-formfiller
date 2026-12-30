"""The Configuration tab: the CRM connection values and the CRM ids of the list options, set on
the screen by a tester or administrator instead of being typed into backend/.env and
data/crm_ids.json by hand.

Connection values saved here go to CRM_CONFIG (default data/crm_config.json) and override the
CRM_* values of backend/.env; a value never saved here still comes from .env. They apply to
the next request, without a restart. The secret values (ClientAccessKey, X-Api-Key, Bearer
token) are never sent back to the screen: it is only told whether one is set and its last
four characters.

CRM records (a client, deal, company or research item with its CRM number) are added to the
app's own lists, so they can be picked in the form, and their number goes to the id file.
Only records added here can be renamed or removed; the demo options can only be given a CRM id.

Access: when CONFIG_PASSWORD is set, every call needs it in the X-Config-Password header.
When it is blank, anyone who can open the screen can change these values (fine on one
computer, not on a shared server). The voice assistant has no way to call any of this.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..form_spec import OPTION_KINDS
from . import crm_clients
from .crm import config_problem, write_private

log = logging.getLogger("crm")

SECRETS = ("client_access_key", "api_key", "bearer_token")
TEXT_FIELDS = ("url", "client_access_key", "api_key", "reg_id", "bearer_token", "uuqid")
FLAGS = ("enabled", "is_potential", "send_files")
PREFIX = {"clients": "cli", "deals": "deal", "companies": "co", "research": "res"}
ADDED = "crm-cli-", "crm-deal-", "crm-co-", "crm-res-"   # id prefixes of the records added in this tab
IMPORTED = ("crm-frep-", "crm-comprep-")         # clients from the CRM's own list (crm_clients.py)
HEADER_SAFE = re.compile(r"[\x21-\x7e]*")        # header values: printable, no spaces or line breaks


@dataclass(frozen=True)
class CrmConfig:
    enabled: bool
    url: str
    client_access_key: str
    api_key: str
    reg_id: str
    bearer_token: str
    uuqid: str
    is_potential: bool
    send_files: bool

    def problem(self) -> str | None:
        """Why nothing is sent at the moment, or None when sending is on."""
        if not self.url:
            return "no CRM address is set"
        if not self.enabled:
            return "sending to the CRM is turned off"
        return config_problem(self.url)


def token_expiry(token: str) -> dict | None:
    """When a JWT login token runs out ("exp"), read without checking its signature: only shown
    to the tester. None for a token that is not a JWT."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        body = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        exp = float(body["exp"])
    except (ValueError, KeyError, TypeError):
        return None
    return {"expires_at": datetime.fromtimestamp(exp).astimezone().isoformat(timespec="minutes"),
            "expired": exp <= time.time()}


class CrmConfigStore:
    """The connection values in force: those saved in the tab, over those of backend/.env."""

    def __init__(self, path: Path, settings: Any):
        self.path, self.settings = path, settings
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._saved: dict[str, Any] = {}
        self.read_problem: str | None = None

    def env(self) -> CrmConfig:
        s = self.settings
        return CrmConfig(enabled=bool(s.crm_url), url=s.crm_url, client_access_key=s.crm_client_access_key,
                         api_key=s.crm_api_key, reg_id=s.crm_reg_id, bearer_token=s.crm_bearer_token,
                         uuqid=s.crm_uuqid, is_potential=s.crm_is_potential, send_files=s.crm_send_files)

    def saved(self) -> dict[str, Any]:
        """The values saved in the tab (read again when the file changes)."""
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._mtime, self._saved, self.read_problem = None, {}, None
            return {}
        if mtime != self._mtime:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("not a JSON object")
                self._saved = {k: raw[k] for k in (*TEXT_FIELDS, *FLAGS)
                               if k in raw and isinstance(raw[k], bool if k in FLAGS else str)}
                self.read_problem = None
            except (OSError, ValueError) as e:
                # A broken file must not silently send with half the values: sending stops.
                self._saved = {"enabled": False}
                self.read_problem = f"{self.path.name} cannot be read ({e}): save the settings again or delete it"
                log.warning("CRM: %s", self.read_problem)
            self._mtime = mtime
        return self._saved

    def current(self) -> CrmConfig:
        return replace(self.env(), **self.saved())

    def update(self, changes: dict[str, Any]) -> CrmConfig:
        with self._lock:
            merged = {**self.saved(), **changes}
            if self.read_problem:                    # start again from what is being saved now
                merged = dict(changes)
            write_private(self.path, json.dumps(merged, indent=2) + "\n")
            self._mtime = None
        log.info("CRM settings changed on the Configuration tab: %s", ", ".join(sorted(changes)) or "nothing")
        return self.current()

    def reset(self) -> None:
        """Forget the values saved in the tab: backend/.env applies again."""
        with self._lock:
            self.path.unlink(missing_ok=True)
            self._mtime = None
        log.info("CRM settings saved on the Configuration tab were removed; backend/.env applies")

    def public(self) -> dict:
        """What the screen is shown: everything except the secret values themselves."""
        cfg, saved, env = self.current(), self.saved(), self.env()
        view: dict[str, Any] = {k: v for k, v in asdict(cfg).items() if k not in SECRETS}
        view["secrets"] = {k: {"set": bool(getattr(cfg, k)),
                               "ends": getattr(cfg, k)[-4:] if len(getattr(cfg, k)) >= 12 else None}
                           for k in SECRETS}
        view["source"] = {k: "screen" if k in saved else ("env" if getattr(env, k) not in ("", False) else "default")
                          for k in (*TEXT_FIELDS, *FLAGS)}
        view["token"] = token_expiry(cfg.bearer_token) if cfg.bearer_token else None
        view["problem"] = self.read_problem or cfg.problem()
        view["active"] = cfg.problem() is None and not self.read_problem
        view["file"] = self.path.name
        return view


# ------------------------------------------------------------------------------- access
def guard(request: Request) -> None:
    s = request.app.state.settings
    origin = request.headers.get("origin")
    if origin and origin not in s.allowed_origins:
        raise HTTPException(403, "origin not allowed")
    if s.config_password:
        given = request.headers.get("x-config-password", "")
        if not hmac.compare_digest(given.encode(), s.config_password.encode()):
            time.sleep(1)                            # slows down guessing (sync route: a worker thread)
            raise HTTPException(401, "the Configuration password is needed" if not given else "wrong password")


router = APIRouter(prefix="/api/crm/config")


def _store(request: Request) -> CrmConfigStore:
    store = getattr(request.app.state, "crm_config", None)
    if store is None:
        raise HTTPException(503, "the CRM settings are not available")
    return store


def _changed(request: Request) -> None:
    sender = getattr(request.app.state, "crm", None)
    if sender is not None:
        sender.recheck_held()


@router.get("/access")
def config_access(request: Request) -> dict:
    """Whether the tab asks for a password (the password itself is checked by the other calls)."""
    return {"password_required": bool(request.app.state.settings.config_password)}


@router.get("", dependencies=[Depends(guard)])
def get_config(request: Request) -> dict:
    return {"connection": _store(request).public(), "records": _records(request),
            "clients_source": _clients_view(request),
            "password_required": bool(request.app.state.settings.config_password)}


class ConnectionChange(BaseModel):
    """Only the fields sent change. A secret left out (or null) keeps its value; "" clears it."""
    enabled: bool | None = None
    url: str | None = Field(None, max_length=500)
    client_access_key: str | None = Field(None, max_length=1000)
    api_key: str | None = Field(None, max_length=1000)
    reg_id: str | None = Field(None, max_length=200)
    bearer_token: str | None = Field(None, max_length=8000)
    uuqid: str | None = Field(None, max_length=200)
    is_potential: bool | None = None
    send_files: bool | None = None


@router.put("/connection", dependencies=[Depends(guard)])
def put_connection(change: ConnectionChange, request: Request) -> dict:
    store = _store(request)
    changes: dict[str, Any] = {}
    for k, v in change.model_dump(exclude_none=True).items():
        if isinstance(v, str):
            v = v.strip()
            if k == "bearer_token" and v.lower().startswith("bearer "):
                v = v[7:].strip()                    # pasted with its "Bearer " in front
            if k != "url" and not HEADER_SAFE.fullmatch(v):
                raise HTTPException(422, f"{k} has spaces, line breaks or other characters a header cannot carry")
        changes[k] = v
    after = replace(store.current(), **changes)
    if after.url and (problem := config_problem(after.url)):
        raise HTTPException(422, problem)
    if after.enabled and not after.url:
        raise HTTPException(422, "set the CRM address before turning sending on")
    store.update(changes)
    _changed(request)
    return store.public()


@router.delete("/connection", dependencies=[Depends(guard)])
def reset_connection(request: Request) -> dict:
    store = _store(request)
    store.reset()
    _changed(request)
    return store.public()


# ------------------------------------------------------------------------------- CRM records
ClientType = Literal["fund", "exec"]
CrmId = Field(pattern=r"^\d{1,12}$", description="the CRM's number for the record")


def _mapping(kind: str, option_id: str, value: Any) -> tuple[str | None, str | None]:
    """(crm id, client type) of one option, as the sender will read it."""
    if option_id.isdigit():
        return option_id, None
    if kind == "clients":
        if isinstance(value, dict):
            if value.get("IdFrep"):
                return str(value["IdFrep"]), "fund"
            if value.get("IdComprep"):
                return str(value["IdComprep"]), "exec"
            if "IdComprep" in value:
                return None, "exec"
            return None, "fund" if "IdFrep" in value else None
        if isinstance(value, (str, int)) and str(value):
            return str(value), "fund"
        return None, None
    if isinstance(value, (str, int)) and str(value):
        return str(value), None
    return None, None


def _client_value(crm_id: str, client_type: ClientType) -> dict:
    return {"IdFrep": crm_id} if client_type == "fund" else {"IdComprep": crm_id}


def _records(request: Request) -> dict:
    ids = request.app.state.crm.ids
    out: dict[str, Any] = {"problem": ids.problem(), "kinds": {}}
    for kind in OPTION_KINDS:
        mapped = ids.entries(kind)
        rows = []
        for o in request.app.state.catalog.type_ahead(kind, "", 100_000):
            if o.id.startswith(IMPORTED):
                continue                             # the CRM's own client list: shown as a count
            crm_id, client_type = _mapping(kind, o.id, mapped.get(o.id))
            if kind == "clients" and client_type is None:
                client_type = "fund" if (o.sublabel or "").strip().lower() == "fund client" else "exec"
            rows.append({"id": o.id, "label": o.label, "sublabel": o.sublabel, "crm_id": crm_id,
                         "client_type": client_type, "added": o.id.startswith(ADDED),
                         "fixed": o.id.isdigit()})
        out["kinds"][kind] = rows
    out["imported_clients"] = request.app.state.db.count_imported_clients()["total"]
    return out


def _reload_catalog(request: Request) -> None:
    rebuild_catalog(request.app.state)


def rebuild_catalog(state: Any) -> None:
    """The lists the form searches, as they are now in the database."""
    source = getattr(state, "crm_clients", None)
    # The demo clients give way only once the CRM's clients are in: a list that cannot be loaded
    # yet (say, the CRM refuses the login) must not leave the Fund Client field empty.
    hide = bool(source and source.hides_demo()) and state.db.count_imported_clients()["total"] > 0
    state.catalog = state.db.load_catalog(hide_demo_clients=hide)


class NewRecord(BaseModel):
    kind: Literal["clients", "deals", "companies", "research"]
    label: str = Field(min_length=1, max_length=150)
    sublabel: str | None = Field(None, max_length=150)
    crm_id: str = CrmId
    client_type: ClientType | None = None


@router.post("/records", dependencies=[Depends(guard)])
def add_record(rec: NewRecord, request: Request) -> dict:
    label = " ".join(rec.label.split())
    if not label:
        raise HTTPException(422, "give the record a name")
    if rec.kind == "clients" and rec.client_type is None:
        raise HTTPException(422, "say whether the client is a Fund Client (IdFrep) or a Company Exec (IdComprep)")
    sublabel = " ".join((rec.sublabel or "").split()) or (
        ("Fund Client" if rec.client_type == "fund" else "Company Exec") if rec.kind == "clients" else None)
    option_id = f"crm-{PREFIX[rec.kind]}-{rec.crm_id}"
    if request.app.state.catalog.get(option_id) is not None:
        raise HTTPException(409, f"CRM {rec.kind[:-1] if rec.kind != 'research' else 'research item'} "
                                 f"{rec.crm_id} is already in the list")
    value: Any = _client_value(rec.crm_id, rec.client_type) if rec.kind == "clients" else int(rec.crm_id)
    try:
        request.app.state.crm.ids.put(rec.kind, option_id, value, f"{label} ({sublabel})" if sublabel else label)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    request.app.state.db.add_option(option_id, rec.kind, label, sublabel)
    _reload_catalog(request)
    _changed(request)
    log.info("CRM record added on the Configuration tab: %s %s", rec.kind, option_id)
    return {"id": option_id, "records": _records(request)}


class RecordChange(BaseModel):
    crm_id: str | None = Field(None, pattern=r"^\d{1,12}$")   # null: no CRM id (activities using it are held)
    client_type: ClientType | None = None
    label: str | None = Field(None, min_length=1, max_length=150)      # only for records added here
    sublabel: str | None = Field(None, max_length=150)


@router.put("/records/{option_id}", dependencies=[Depends(guard)])
def change_record(option_id: str, change: RecordChange, request: Request) -> dict:
    option = request.app.state.catalog.get(option_id)
    if option is None:
        raise HTTPException(404, "no such option")
    if option_id.isdigit() or option_id.startswith(IMPORTED):
        raise HTTPException(409, "this option's id is already its CRM number")
    added = option_id.startswith(ADDED)
    if (change.label is not None or change.sublabel is not None) and not added:
        raise HTTPException(409, "only records added on this tab can be renamed")
    kind, fields = option.kind, change.model_fields_set
    if kind == "clients" and change.crm_id and change.client_type is None:
        raise HTTPException(422, "say whether the client is a Fund Client (IdFrep) or a Company Exec (IdComprep)")
    if "crm_id" in fields and change.crm_id is None and added:
        raise HTTPException(422, "a record added here needs its CRM number (remove it instead)")
    label, sublabel = option.label, option.sublabel
    renamed = added and ("label" in fields or "sublabel" in fields)
    if renamed:
        label = " ".join((change.label or option.label).split())
        if "sublabel" in fields:
            sublabel = " ".join((change.sublabel or "").split()) or None
        if not label:
            raise HTTPException(422, "give the record a name")
    ids = request.app.state.crm.ids
    if "crm_id" in fields:
        value: Any = None
        if change.crm_id:
            value = _client_value(change.crm_id, change.client_type) if kind == "clients" else int(change.crm_id)
    else:
        value = ids.entries(kind).get(option_id)    # renamed only: the CRM id stays
    try:
        if "crm_id" in fields or (renamed and value is not None):
            ids.put(kind, option_id, value, f"{label} ({sublabel})" if sublabel else label)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    if renamed:
        request.app.state.db.update_option(option_id, label, sublabel)
    _reload_catalog(request)
    _changed(request)
    return {"records": _records(request)}


@router.delete("/records/{option_id}", dependencies=[Depends(guard)])
def remove_record(option_id: str, request: Request) -> dict:
    option = request.app.state.catalog.get(option_id)
    if option is None:
        raise HTTPException(404, "no such option")
    if option_id.startswith(IMPORTED):
        raise HTTPException(409, "this client comes from the CRM's client list: it goes when the CRM removes it")
    if not option_id.startswith(ADDED):
        raise HTTPException(409, "only records added on this tab can be removed")
    try:
        request.app.state.crm.ids.put(option.kind, option_id, None)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    request.app.state.db.delete_option(option_id)
    _reload_catalog(request)
    log.info("CRM record removed on the Configuration tab: %s", option_id)
    return {"records": _records(request)}


# ------------------------------------------------------------------------------- names the assistant learned
class LearnedName(BaseModel):
    kind: Literal["clients", "deals"]
    heard: str = Field(min_length=1, max_length=200)


@router.get("/learned-names", dependencies=[Depends(guard)])
def learned_names(request: Request) -> dict:
    """How the voice assistant heard names that people then chose from the list."""
    return {"names": request.app.state.db.learned_names()}


@router.delete("/learned-names", dependencies=[Depends(guard)])
def forget_learned_name(body: LearnedName, request: Request) -> dict:
    if not request.app.state.db.forget_name(body.kind, body.heard):
        raise HTTPException(404, "no such learned name")
    _reload_catalog(request)
    return {"names": request.app.state.db.learned_names()}


# ------------------------------------------------------------------------------- the CRM's client list
def _clients(request: Request) -> crm_clients.ClientSync:
    sync = getattr(request.app.state, "crm_client_sync", None)
    if sync is None:
        raise HTTPException(503, "the client list is not available")
    return sync


def _clients_view(request: Request) -> dict:
    return request.app.state.crm_clients.public(request.app.state.db.count_imported_clients())


class ClientListSpec(BaseModel):
    """One address of the CRM's client lists. Without an id it is a new one."""
    id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{1,40}$")
    name: str = Field("", max_length=60)
    url: str = Field(max_length=1000)
    client_type: ClientType = "fund"
    method: Literal["GET", "POST"] = "GET"
    body: str = Field("", max_length=10_000)
    list_path: str = Field("", max_length=200)
    id_field: str = Field("", max_length=200)
    name_field: str = Field("", max_length=200)
    description_field: str = Field("", max_length=200)


class ClientSourceChange(BaseModel):
    """Only the fields sent change. api_key left out (or null) keeps the key; "" removes it.
    lists, when sent, is the whole set of addresses (in the order shown)."""
    enabled: bool | None = None
    api_key: str | None = Field(None, max_length=2000)
    key_header: str | None = Field(None, max_length=64)
    use_crm_headers: bool | None = None
    hide_demo_clients: bool | None = None
    refresh_hours: int | None = Field(None, ge=0, le=168)
    lists: list[ClientListSpec] | None = Field(None, max_length=crm_clients.MAX_LISTS)


def _source_changes(change: ClientSourceChange | None) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for k, v in (change.model_dump(exclude_none=True, exclude={"lists"}) if change else {}).items():
        if isinstance(v, str):
            v = v.strip()
        if k == "api_key" and v.lower().startswith("bearer "):
            v = v[7:].strip()
        if k == "api_key" and not HEADER_SAFE.fullmatch(v):
            raise HTTPException(422, "the API key has spaces, line breaks or other characters a header cannot carry")
        if k == "key_header" and not crm_clients.HEADER_NAME.fullmatch(v):
            raise HTTPException(422, "the header name may hold only letters, digits and '-'")
        changes[k] = v
    if change is not None and change.lists is not None:
        lists, seen = [], set()
        for n, spec in enumerate(change.lists, 1):
            lst = {k: (v.strip() if isinstance(v, str) else v) for k, v in spec.model_dump().items()}
            lst["id"] = lst["id"] or crm_clients.new_list_id()
            if lst["id"] in seen:
                raise HTTPException(422, f"address {n}: the same list twice")
            seen.add(lst["id"])
            title = crm_clients.list_title(lst, n)
            if not lst["url"]:
                raise HTTPException(422, f"{title}: give its address")
            if problem := crm_clients.list_problem(lst):
                raise HTTPException(422, f"{title}: {problem}")
            if lst["method"] == "POST" and lst["body"]:
                try:
                    json.loads(lst["body"])
                except ValueError as e:
                    raise HTTPException(422, f"{title}: the request body is not JSON: {e}") from e
            lists.append(lst)
        changes["lists"] = lists
    return changes


@router.put("/clients-source", dependencies=[Depends(guard)])
def put_clients_source(change: ClientSourceChange, request: Request) -> dict:
    store: crm_clients.ClientSourceStore = request.app.state.crm_clients
    changes = _source_changes(change)
    after = {**store.current(), **changes}
    if after["enabled"] and not after["lists"]:
        raise HTTPException(422, "add a client list address before turning the lists on")
    store.update(changes)
    _reload_catalog(request)                         # turning it on or off shows or hides the demo clients
    return _clients_view(request)


@router.post("/clients-source/test", dependencies=[Depends(guard)])
def test_clients_source(request: Request, change: ClientSourceChange | None = None) -> dict:
    """What "Load clients now" would bring from each address, with the values on the screen
    (saved or not). Nothing is changed."""
    src = {**request.app.state.crm_clients.current(), **_source_changes(change)}
    try:
        return _clients(request).test(src)
    except crm_clients.ClientListError as e:
        return {"ok": False, "error": str(e), "lists": [], "merged": 0}


@router.post("/clients-source/load", dependencies=[Depends(guard)])
def load_clients(request: Request) -> dict:
    try:
        result = _clients(request).load("by hand")
    except crm_clients.ClientListError as e:
        raise HTTPException(409, str(e)) from e
    _changed(request)
    return {"result": result, "clients_source": _clients_view(request), "records": _records(request)}
