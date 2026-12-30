"""The Fund Client / Company Exec list loaded from the CRM's own client APIs.

The CRM lists its fund clients and its company executives at different addresses, behind the
same API key. Every address entered on the Configuration tab is loaded and the results are
merged into the form's one Fund Client / Company Exec list. Each client keeps the CRM's number
and kind in its option id (crm-frep-7729 is IdFrep 7729, crm-comprep-1234 is IdComprep 1234),
so nothing has to be mapped by hand and every activity is sent with the right number.

Shared by all the addresses (set on the tab, or CRM_CLIENTS_API_KEY in backend/.env): the key
and the header that carries it, whether the CRM connection's own headers are sent too, hiding
the demo clients, and how often the lists are refreshed. Each address has its own kind (Fund
Client or Company Exec), method and, when they cannot be found automatically, where its list
and each client's number and name are in the answer. CRM_CLIENTS_URL and CRM_EXECS_URL in .env
give a fund client and a company exec address until the tab saves its own.

"Test" shows what each address would bring without changing anything; "Load clients now"
replaces the list; it is also refreshed every few hours. Nothing is guessed and nothing is
lost: an entry without a numeric id or a name is skipped (and counted); an address that cannot
be read, or holds no usable client, keeps the clients it gave last time while the others are
updated. The demo clients are hidden from the form while the CRM's lists are used (they stay
in the database). The voice assistant cannot use any of this; it only matches names against
the list. Nothing is ever written to the CRM here: this only reads its lists.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import httpx

from .crm import config_problem, write_private

log = logging.getLogger("crm")

SHARED_DEFAULTS: dict[str, Any] = {
    "enabled": False, "api_key": "", "key_header": "X-Api-Key", "use_crm_headers": True,
    "hide_demo_clients": True, "refresh_hours": 24,
}
LIST_DEFAULTS: dict[str, Any] = {
    "id": "", "name": "", "url": "", "client_type": "fund", "method": "GET", "body": "",
    "list_path": "", "id_field": "", "name_field": "", "description_field": "",
}
SECRET = "api_key"
TYPES = {"enabled": bool, "use_crm_headers": bool, "hide_demo_clients": bool, "refresh_hours": int}
MAX_LISTS = 10
MAX_BYTES = 20 * 1024 * 1024
MAX_CLIENTS = 50_000
RETRY_FAILED_S = 900                    # a failed automatic refresh is tried again after 15 min
HEADER_NAME = re.compile(r"[A-Za-z0-9-]{1,64}")
KIND_LABEL = {"fund": "Fund Client", "exec": "Company Exec"}

# Where the list and the fields usually are, looked up in this order (any letter case).
LIST_KEYS = ("data", "result", "results", "items", "clients", "records", "value", "rows", "list", "response", "payload")
ID_FIELDS = {
    "fund": ("IdFrep", "FrepId", "IdFundRep", "IdFundClient", "FundClientId", "IdClient", "ClientId", "Id", "ID", "Value"),
    "exec": ("IdComprep", "ComprepId", "IdCompRep", "IdExec", "ExecId", "IdContact", "ContactId", "Id", "ID", "Value"),
}
NAME_FIELDS = ("Name", "FundName", "FundClientName", "ClientName", "FrepName", "ComprepName", "ContactName",
               "FullName", "DisplayName", "Text", "Label", "Title")
DESCRIPTION_FIELDS = ("CompanyName", "Company", "FundHouse", "Organisation", "Organization", "Firm", "Designation")
# A fund rep or a company exec is a person at a firm. When the answer gives the person's own name,
# that is the client's name, and the firm and the role describe them: "Asha Rao", "Fund Client ·
# HDFC AMC, Fund Manager". Named after the firm instead, every person at one fund looked the same
# ("HDFC AMC" five times), so neither the voice assistant nor a person could tell them apart.
PERSON_FIELDS = ("FrepName", "ComprepName", "ContactName", "FullName", "PersonName")
ORG_FIELDS = ("FundName", "FundDisplayName", "CompanyName", "Company", "FundHouse", "Organisation", "Organization", "Firm")
ROLE_FIELDS = ("Designation", "Title", "Role", "JobTitle")


class ClientListError(Exception):
    """The list could not be loaded; what it gave before is kept."""


def new_list_id() -> str:
    return "list-" + secrets.token_hex(4)


def clean_list(raw: Any) -> dict | None:
    """One saved address, with only known keys of the right type (None when unusable)."""
    if not isinstance(raw, dict):
        return None
    out = {k: raw[k] for k in LIST_DEFAULTS if isinstance(raw.get(k), str)}
    out = {**LIST_DEFAULTS, **out}
    if out["client_type"] not in KIND_LABEL:
        out["client_type"] = "fund"
    if out["method"] not in ("GET", "POST"):
        out["method"] = "GET"
    if not out["id"]:
        out["id"] = new_list_id()
    return out


def list_title(lst: dict, n: int) -> str:
    return lst.get("name") or f"{'Fund client' if lst['client_type'] == 'fund' else 'Company exec'} list {n}"


# ------------------------------------------------------------------------------- settings
class ClientSourceStore:
    """Settings of the client lists (saved by the tab) and the result of the last load."""

    def __init__(self, path: Path, settings: Any):
        self.path, self.settings = path, settings
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("CRM client lists: %s cannot be read (%s): its settings are ignored", self.path.name, e)
            return {"source": {"enabled": False}, "state": {"last_error": f"{self.path.name} cannot be read: save the settings again"}}

    def saved(self) -> dict:
        source = self._read().get("source", {})
        out = {k: v for k, v in source.items() if k in SHARED_DEFAULTS and isinstance(v, TYPES.get(k, str))
               and not (k == "refresh_hours" and isinstance(v, bool))}
        if isinstance(source.get("lists"), list):
            out["lists"] = [x for x in (clean_list(r) for r in source["lists"][:MAX_LISTS]) if x]
        elif source.get("url"):                    # saved before there could be several addresses
            out["lists"] = [clean_list({**source, "id": "list-1"})]
        return out

    def env_lists(self) -> list[dict]:
        s = self.settings
        lists = []
        if s.crm_clients_url:
            lists.append({**LIST_DEFAULTS, "id": "env-fund", "name": "Fund clients", "url": s.crm_clients_url})
        if s.crm_execs_url:
            lists.append({**LIST_DEFAULTS, "id": "env-exec", "name": "Company execs", "url": s.crm_execs_url,
                          "client_type": "exec"})
        return lists

    def env(self) -> dict:
        lists = self.env_lists()
        return {**SHARED_DEFAULTS, "api_key": self.settings.crm_clients_api_key, "enabled": bool(lists), "lists": lists}

    def current(self) -> dict:
        return {**self.env(), **self.saved()}

    def state(self) -> dict:
        return self._read().get("state", {})

    def update(self, changes: dict) -> None:
        with self._lock:
            raw = self._read()
            raw["source"] = {**self.saved(), **changes}
            write_private(self.path, json.dumps(raw, indent=2) + "\n")

    def set_state(self, **values: Any) -> None:
        with self._lock:
            raw = self._read()
            raw["state"] = {**raw.get("state", {}), **values}
            write_private(self.path, json.dumps(raw, indent=2) + "\n")

    def hides_demo(self) -> bool:
        c = self.current()
        return bool(c["enabled"] and c["hide_demo_clients"])

    def problem(self, c: dict | None = None) -> str | None:
        c = c or self.current()
        if not c["lists"]:
            return "no client list address is set"
        for n, lst in enumerate(c["lists"], 1):
            if problem := list_problem(lst):
                return f"{list_title(lst, n)}: {problem}"
        return None

    def public(self, imported: dict[str, int]) -> dict:
        c, saved, env = self.current(), self.saved(), self.env()
        view = {k: v for k, v in c.items() if k != SECRET}
        key = c[SECRET]
        view["secret"] = {"set": bool(key), "ends": key[-4:] if len(key) >= 12 else None}
        view["source"] = {k: "screen" if k in saved else
                          ("env" if k in ("api_key", "enabled", "lists") and env.get(k) not in (None, "", False, []) else "default")
                          for k in (*SHARED_DEFAULTS, "lists")}
        view["problem"] = self.problem(c)
        state = dict(self.state())
        state["lists"] = {i: {k: v for k, v in st.items() if k != "ids"}       # not the thousands of ids
                          for i, st in (state.get("lists") or {}).items() if isinstance(st, dict)}
        view["state"] = state
        view["imported"] = imported
        return view


def list_problem(lst: dict) -> str | None:
    if not lst["url"]:
        return "no address"
    problem = config_problem(lst["url"])
    return problem.replace("CRM_URL", "The address") if problem else None


# ------------------------------------------------------------------------------- reading the answer
def _lower_keys(d: dict) -> dict[str, str]:
    return {k.lower(): k for k in d}


def _value(item: Any, path: str) -> Any:
    """item at a dotted path ("contact.name", "items.0.id"); None when it is not there."""
    v = item
    for part in path.split("."):
        part = part.strip()
        if isinstance(v, dict):
            key = part if part in v else _lower_keys(v).get(part.lower())
            v = v.get(key) if key is not None else None
        elif isinstance(v, list) and part.isdigit() and int(part) < len(v):
            v = v[int(part)]
        else:
            return None
    return v


def _text(item: Any, spec: str, sep: str = " ") -> str | None:
    """A field as text. "FirstName+LastName" joins several (with `sep`: spaces for a name, ", "
    for a description); "A|B" uses B for an entry whose A is empty."""
    for alternative in spec.split("|"):
        parts = []
        for path in alternative.split("+"):
            v = _value(item, path)
            if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
                parts.append(" ".join(str(v).split()))
        if parts:
            return sep.join(parts)
    return None


def find_list(data: Any, path: str) -> tuple[list, str]:
    """The list of clients in the answer, and where it was found ("" = the answer itself)."""
    if path.strip():
        found = _value(data, path.strip())
        if not isinstance(found, list):
            raise ClientListError(f"there is no list at '{path}' in the answer")
        return found, path.strip()
    if isinstance(data, list):
        return data, ""
    if isinstance(data, dict):
        lower = _lower_keys(data)
        for name in LIST_KEYS:
            if name in lower and isinstance(data[lower[name]], list):
                return data[lower[name]], lower[name]
        for name in LIST_KEYS:                     # one level down: {"data": {"items": [...]}}
            inner = data.get(lower.get(name, ""))
            if isinstance(inner, dict):
                try:
                    found, where = find_list(inner, "")
                    return found, f"{lower[name]}.{where}" if where else lower[name]
                except ClientListError:
                    pass
        lists = [k for k, v in data.items() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if len(lists) == 1:
            return data[lists[0]], lists[0]
    raise ClientListError("no list of clients was found in the answer: give the list's place (e.g. data.items)")


def _detect(items: list, candidates: tuple[str, ...]) -> str | None:
    """The first candidate field present in at least half of the first entries (any letter case)."""
    sample = [i for i in items[:50] if isinstance(i, dict)]
    if not sample:
        return None
    for c in candidates:
        hits = [i for i in sample if c.lower() in _lower_keys(i)]
        if len(hits) * 2 >= len(sample):
            return _lower_keys(hits[0])[c.lower()]
    return None


def _detect_filled(items: list, candidates: tuple[str, ...]) -> str | None:
    """Like _detect, but the field must also hold text in at least half of the first entries
    (a field that is always there but always null says nothing)."""
    sample = [i for i in items[:50] if isinstance(i, dict)]
    for c in candidates:
        hits = [i for i in sample if c.lower() in _lower_keys(i) and _text(i, _lower_keys(i)[c.lower()])]
        if sample and len(hits) * 2 >= len(sample):
            return _lower_keys(hits[0])[c.lower()]
    return None


def _person_fields(items: list) -> tuple[str | None, str | None]:
    """(name, description) when the entries are people: the person's own name (with the firm's
    name for an entry that has none), and the firm and the role. (None, None) otherwise."""
    person = _detect_filled(items, PERSON_FIELDS)
    if not person:
        first, last = _detect_filled(items, ("FirstName",)), _detect_filled(items, ("LastName",))
        if first or last:
            middle = _detect(items, ("MiddleName",))
            person = "+".join(f for f in (first or _detect(items, ("FirstName",)), middle,
                                          last or _detect(items, ("LastName",))) if f)
    if not person:
        return None, None
    org, role = _detect_filled(items, ORG_FIELDS), _detect_filled(items, ROLE_FIELDS)
    name = f"{person}|{org}" if org else person
    return name, "+".join(f for f in (org, role) if f) or None


def parse_clients(data: Any, src: dict) -> dict:
    """The answer turned into clients: {rows: [(crm_id, name, description)], skipped, detected}."""
    items, where = find_list(data, src.get("list_path", ""))
    kind = src.get("client_type", "fund")
    id_field = src.get("id_field", "").strip() or _detect(items, ID_FIELDS[kind])
    person_name, person_desc = _person_fields(items)
    name_field = src.get("name_field", "").strip() or person_name or _detect(items, NAME_FIELDS)
    desc_field = src.get("description_field", "").strip() or \
        (person_desc if name_field == person_name else None) or _detect(items, DESCRIPTION_FIELDS)
    if desc_field == name_field:
        desc_field = None
    if not id_field or not name_field:
        fields = sorted(items[0])[:30] if items and isinstance(items[0], dict) else []
        raise ClientListError(
            f"found {len(items)} entries, but not which field holds the client's "
            f"{'number' if not id_field else 'name'}: give it (fields: {', '.join(fields) or 'none'})")
    rows, skipped, seen = [], {"no number": 0, "no name": 0, "repeated": 0, "not an entry": 0}, set()
    for item in items:
        if not isinstance(item, dict):
            skipped["not an entry"] += 1
            continue
        raw_id = _value(item, id_field)
        crm_id = str(raw_id).strip() if isinstance(raw_id, (int, str)) and not isinstance(raw_id, bool) else ""
        if not re.fullmatch(r"\d{1,12}", crm_id):
            skipped["no number"] += 1
            continue
        name = _text(item, name_field)
        if not name:
            skipped["no name"] += 1
            continue
        if crm_id in seen:
            skipped["repeated"] += 1
            continue
        seen.add(crm_id)
        desc = (_text(item, desc_field, ", ") or "") if desc_field else ""
        if desc == name or desc.startswith(name + ", "):
            desc = desc[len(name) + 2:]          # named after its fund: the fund is not said twice
        rows.append((crm_id, name[:150], desc[:150]))
    if len(rows) > MAX_CLIENTS:
        raise ClientListError(f"the answer holds {len(rows)} clients; at most {MAX_CLIENTS} can be loaded")
    return {"rows": rows, "found": len(items), "skipped": {k: v for k, v in skipped.items() if v},
            "detected": {"list_path": where, "id_field": id_field, "name_field": name_field,
                         "description_field": desc_field or ""},
            "fields": sorted(items[0])[:40] if items and isinstance(items[0], dict) else []}


# ------------------------------------------------------------------------------- loading
def request_headers(shared: dict, lst: dict, crm_headers: dict[str, str]) -> dict[str, str]:
    h = {"Accept": "application/json", "User-Agent": "ActivityAssistant-CRM/1"}
    if shared["use_crm_headers"]:
        h.update({k: v for k, v in crm_headers.items() if k not in ("Content-Type", "Accept", "User-Agent")})
    if lst["method"] == "POST":
        h["Content-Type"] = "application/json"
    if shared[SECRET]:
        if shared["key_header"].lower() == "authorization":
            h["Authorization"] = f"Bearer {shared[SECRET]}"
        else:
            h[shared["key_header"]] = shared[SECRET]
    return h


def fetch(shared: dict, lst: dict, crm_headers: dict[str, str], timeout: float) -> Any:
    """GET (or POST) one list and return its JSON. Raises ClientListError with the reason."""
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            with client.stream(lst["method"], lst["url"], headers=request_headers(shared, lst, crm_headers),
                               content=lst["body"].encode() if lst["method"] == "POST" and lst["body"] else None) as r:
                chunks, size = [], 0
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ClientListError(f"the answer is larger than {MAX_BYTES // (1024 * 1024)} MB")
                    chunks.append(chunk)
                body = b"".join(chunks)
    except httpx.HTTPError as e:
        raise ClientListError(f"could not reach the address ({type(e).__name__})") from e
    text = body.decode("utf-8", "replace")
    if r.status_code in (401, 403):
        raise ClientListError(f"HTTP {r.status_code}: the CRM refused the key: {text[:200]}")
    if not 200 <= r.status_code < 300:
        raise ClientListError(f"HTTP {r.status_code}: {text[:300]}")
    try:
        return json.loads(text)
    except ValueError as e:
        raise ClientListError(f"the answer is not JSON: {text[:200]}") from e


# ------------------------------------------------------------------------------- pages
# A list given in pages (…?pageIndex=1&pageSize=10&offset=1) is read page after page until it
# ends. How the CRM counts its pages is learnt on page 2: the first way of asking for it that
# brings new clients is used for the rest.
PAGE_PARAMS = ("pageindex", "pagenumber", "pageno", "pagenum", "currentpage", "page")
SIZE_PARAMS = ("pagesize", "per_page", "perpage", "limit", "take", "size", "rows", "pagelength")
OFFSET_PARAMS = ("offset", "skip", "start")
TOTAL_KEYS = ("totalcount", "totalrecords", "totalrows", "totalitems", "recordstotal", "total")
TOTAL_PAGE_KEYS = ("totalpages", "pagecount", "total_pages", "numberofpages")
MAX_PAGES = 1000


class Pager:
    """Where a list's page settings are (the address or the POST body) and how to ask for page n."""

    def __init__(self, lst: dict):
        self.lst, self.where, self.values = lst, "", {}
        if lst["method"] == "POST" and lst["body"]:
            try:
                body = json.loads(lst["body"])
            except ValueError:
                body = None
            if isinstance(body, dict):
                self._find("body", {k: v for k, v in body.items() if isinstance(v, (int, str))})
        if not self.where:
            self._find("query", dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(lst["url"]).query, keep_blank_values=True)))

    def _find(self, where: str, values: dict) -> None:
        lower = {k.lower(): k for k in values}
        found = {role: next((lower[n] for n in names if n in lower and _int(values[lower[n]]) is not None), None)
                 for role, names in (("page", PAGE_PARAMS), ("size", SIZE_PARAMS), ("offset", OFFSET_PARAMS))}
        if found["page"] or found["offset"]:
            self.where, self.keys = where, found
            self.values = {role: _int(values[k]) for role, k in found.items() if k}

    @property
    def paged(self) -> bool:
        return bool(self.where)

    @property
    def size(self) -> int | None:
        return self.values.get("size")

    def modes(self) -> list[str]:
        """The ways of asking for the next page, the likeliest first."""
        if self.keys["page"] and self.keys["offset"]:
            return ["page", "page+rows", "page+offset"]      # offset unchanged, offset in rows, offset in pages
        return ["page"] if self.keys["page"] else ["rows", "offset"]

    def request(self, n: int, mode: str, per_page: int) -> dict:
        """The list's settings asking for page n (page 1 = as given)."""
        step = n - 1
        new: dict[str, int] = {}
        if self.keys["page"]:
            new[self.keys["page"]] = self.values["page"] + step
        if self.keys["offset"] and mode in ("rows", "page+rows"):
            new[self.keys["offset"]] = self.values["offset"] + step * per_page
        elif self.keys["offset"] and mode in ("offset", "page+offset"):
            new[self.keys["offset"]] = self.values["offset"] + step
        if self.where == "body":
            body = json.loads(self.lst["body"])
            body.update(new)
            return {**self.lst, "body": json.dumps(body)}
        parts = urllib.parse.urlsplit(self.lst["url"])
        query = [(k, str(new[k]) if k in new else v)
                 for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)]
        return {**self.lst, "url": urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))}


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    return int(v) if isinstance(v, str) and re.fullmatch(r"\d{1,9}", v.strip()) else None


def reported_totals(data: Any, list_path: str) -> tuple[int | None, int | None]:
    """The total number of clients and of pages, when the answer says (beside the list or at the top)."""
    places = [data]
    if list_path and "." in list_path:
        places.insert(0, _value(data, list_path.rsplit(".", 1)[0]))
    total = pages = None
    for place in places:
        if not isinstance(place, dict):
            continue
        lower = _lower_keys(place)
        total = total if total is not None else next((_int(place[lower[k]]) for k in TOTAL_KEYS if k in lower and _int(place[lower[k]]) is not None), None)
        pages = pages if pages is not None else next((_int(place[lower[k]]) for k in TOTAL_PAGE_KEYS if k in lower and _int(place[lower[k]]) is not None), None)
    return total, pages


def option_id(kind: str, crm_id: str) -> str:
    return f"crm-{'frep' if kind == 'fund' else 'comprep'}-{crm_id}"


def sublabel(kind: str, description: str) -> str:
    """How a loaded client is described in the merged list: fund clients and company execs
    side by side must be told apart."""
    if kind == "fund":
        return f"Fund Client · {description}" if description else "Fund Client"
    return description or "Company Exec"


class ClientSync:
    """Loads every address and merges them into the app's options. One load at a time."""

    def __init__(self, store: ClientSourceStore, db: Any, crm_headers: Callable[[], dict[str, str]],
                 ids: Any, rebuild_catalog: Callable[[], None], timeout: float):
        self.store, self.db, self.crm_headers, self.ids = store, db, crm_headers, ids
        self.rebuild_catalog, self.timeout = rebuild_catalog, timeout
        self._lock = threading.Lock()

    def _one(self, shared: dict, lst: dict, headers: dict[str, str]) -> dict:
        """One address, every page of it: {rows, found, skipped, detected, fields, data, pages, note}."""
        if problem := list_problem(lst):
            raise ClientListError(problem)
        data = fetch(shared, lst, headers, self.timeout)
        parsed = parse_clients(data, lst)
        parsed.update(data=data, pages=1, note=None)
        pager = Pager(lst)
        per_page = parsed["found"]
        if not pager.paged or per_page == 0:
            return parsed
        pinned = {**lst, **parsed["detected"]}             # later pages are read the way page 1 was
        total, total_pages = reported_totals(data, parsed["detected"]["list_path"])
        rows, seen = list(parsed["rows"]), {r[0] for r in parsed["rows"]}
        skipped = dict(parsed["skipped"])
        found, last_found, page, mode = per_page, per_page, 1, None
        while True:
            if (total is not None and found >= total) or (total_pages is not None and page >= total_pages):
                break
            if mode and last_found < per_page:              # a short page is the last one
                break
            if page >= MAX_PAGES:
                raise ClientListError(f"the list has more than {MAX_PAGES} pages: put a larger page size in the address")
            got, errors = None, []
            for m in [mode] if mode else pager.modes():
                try:
                    d = fetch(shared, pager.request(page + 1, m, per_page), headers, self.timeout)
                    p = parse_clients(d, pinned)
                except ClientListError as e:
                    if mode:
                        raise ClientListError(f"page {page + 1} could not be read: {e}") from e
                    errors.append(str(e))
                    continue
                new = [r for r in p["rows"] if r[0] not in seen]
                if new or p["found"] == 0 or mode:
                    got = (m, p, new)
                    break
            if got is None:                                 # every way gave page 1 again (or failed)
                if errors and len(errors) == len(pager.modes()):
                    raise ClientListError(f"page 2 could not be read: {errors[0]}")
                if total is not None and found < total:
                    raise ClientListError(f"the CRM reports {total} clients but gave the same {found} for every "
                                          "next page asked: tell the developer how its pages work")
                parsed["note"] = "the next page brought no new clients, so the list was read as one page"
                break
            mode, p, new = got
            if not new:
                break
            page += 1
            found += p["found"]
            last_found = p["found"]
            for k, v in p["skipped"].items():
                skipped[k] = skipped.get(k, 0) + v
            skipped["repeated"] = skipped.get("repeated", 0) + len(p["rows"]) - len(new)
            rows += new
            seen.update(r[0] for r in new)
            if len(rows) > MAX_CLIENTS:
                raise ClientListError(f"the list holds more than {MAX_CLIENTS} clients; at most {MAX_CLIENTS} can be loaded")
        parsed.update(rows=rows, found=found, pages=page, skipped={k: v for k, v in skipped.items() if v})
        return parsed

    def test(self, cfg: dict) -> dict:
        """What each address would bring, and the merged total, without changing anything."""
        if not cfg["lists"]:
            raise ClientListError("no client list address is set")
        headers, results, merged = self.crm_headers(), [], set()
        for n, lst in enumerate(cfg["lists"], 1):
            head = {"id": lst["id"], "name": list_title(lst, n), "url": lst["url"], "client_type": lst["client_type"]}
            try:
                parsed = self._one(cfg, lst, headers)
            except ClientListError as e:
                results.append({**head, "ok": False, "error": str(e)})
                continue
            first = None
            try:
                items, _ = find_list(parsed["data"], lst.get("list_path", ""))
                first = json.dumps(items[0], ensure_ascii=False)[:1500] if items else None
            except ClientListError:
                pass
            merged |= {option_id(lst["client_type"], i) for i, _, _ in parsed["rows"]}
            results.append({**head, "ok": True, "found": parsed["found"], "usable": len(parsed["rows"]),
                            "pages": parsed["pages"], "note": parsed["note"],
                            "skipped": parsed["skipped"], "detected": parsed["detected"], "fields": parsed["fields"],
                            "first_entry": first,
                            "sample": [{"crm_id": i, "label": nm, "sublabel": sublabel(lst["client_type"], d)}
                                       for i, nm, d in parsed["rows"][:8]]})
        return {"ok": any(r["ok"] for r in results), "lists": results, "merged": len(merged)}

    def load(self, trigger: str) -> dict:
        if not self._lock.acquire(timeout=120):        # one load at a time: wait for the other
            raise ClientListError("the client lists are being loaded already")
        try:
            return self._load(trigger)
        finally:
            self._lock.release()

    def _load(self, trigger: str) -> dict:
        cfg, state = self.store.current(), self.store.state()
        before = state.get("lists") if isinstance(state.get("lists"), dict) else {}
        self.store.set_state(last_attempt=time.time())
        if not cfg["lists"]:
            self.store.set_state(last_error="no client list address is set", last_error_at=_now())
            raise ClientListError("no client list address is set")
        headers, now = self.crm_headers(), _now()
        rows: dict[str, tuple[str, str]] = {}          # option id -> (name, description): all lists merged
        keep: set[str] = set()                         # what a failed list gave last time
        list_states: dict[str, dict] = {}
        results = []
        for n, lst in enumerate(cfg["lists"], 1):
            title, prev = list_title(lst, n), before.get(lst["id"]) or {}
            try:
                parsed = self._one(cfg, lst, headers)
                if not parsed["rows"]:
                    raise ClientListError(f"the answer holds no usable client ({parsed['found']} entries, "
                                          f"skipped: {parsed['skipped'] or 'none'})")
            except ClientListError as e:
                kept = [i for i in prev.get("ids", []) if isinstance(i, str)]
                keep.update(kept)
                list_states[lst["id"]] = {**prev, "error": str(e), "error_at": now}
                results.append({"id": lst["id"], "name": title, "ok": False, "error": str(e), "kept": len(kept)})
                log.warning("CRM client list '%s' not loaded (%s): %s", title, trigger, e)
                continue
            ids, repeated = [], 0
            for crm_id, name, desc in parsed["rows"]:
                oid = option_id(lst["client_type"], crm_id)
                if oid in rows:
                    repeated += 1                      # the same CRM record in two lists: listed once
                else:
                    rows[oid] = (name, sublabel(lst["client_type"], desc))
                ids.append(oid)
            skipped = {**parsed["skipped"], **({"in another list": repeated} if repeated else {})}
            list_states[lst["id"]] = {"ok_at": now, "error": None, "error_at": None, "total": len(ids),
                                      "pages": parsed["pages"], "skipped": skipped, "ids": ids}
            results.append({"id": lst["id"], "name": title, "ok": True, "total": len(ids), "pages": parsed["pages"],
                            "skipped": skipped})
        failed = [r for r in results if not r["ok"]]
        if len(failed) == len(results):
            message = "; ".join(f"{r['name']}: {r['error']}" for r in failed)
            self.store.set_state(last_error=f"no list could be loaded, the current one is kept ({message})",
                                 last_error_at=now, lists=list_states)
            raise ClientListError(f"no list could be loaded, the current one is kept ({message})")
        result = self.db.replace_imported_clients([(i, nm, d) for i, (nm, d) in rows.items()], keep=keep - set(rows))
        result["duplicates_removed"] = self._remove_hand_added_copies(rows)
        result["lists"] = results
        error = ("; ".join(f"{r['name']}: {r['error']} (its {r['kept']} clients from before are kept)" for r in failed)
                 if failed else None)
        self.store.set_state(last_error=error, last_error_at=now if failed else None, last_ok_at=now, trigger=trigger,
                             lists=list_states, **{k: result[k] for k in ("added", "updated", "removed", "total")})
        self.rebuild_catalog()
        log.info("CRM client lists loaded (%s): %d clients (%d new, %d changed, %d removed), %d of %d lists",
                 trigger, result["total"], result["added"], result["updated"], result["removed"],
                 len(results) - len(failed), len(results))
        return result

    def _remove_hand_added_copies(self, rows: dict[str, Any]) -> int:
        """A client added by hand on the tab (crm-cli-7729) that is now in a CRM list would be
        listed twice: its option goes; its CRM id entry stays, for activities not sent yet."""
        loaded = {("IdFrep" if oid.startswith("crm-frep-") else "IdComprep", oid.rsplit("-", 1)[1]) for oid in rows}
        removed = 0
        for oid, value in self.ids.entries("clients").items():
            if not (oid.startswith("crm-cli-") and isinstance(value, dict)):
                continue
            if any((field, str(value.get(field) or "")) in loaded for field in ("IdFrep", "IdComprep")):
                self.db.delete_option(oid)
                removed += 1
        return removed

    def due(self, now: float) -> bool:
        cfg, state = self.store.current(), self.store.state()
        if not cfg["enabled"] or cfg["refresh_hours"] <= 0 or self.store.problem(cfg):
            return False
        last = state.get("last_attempt")
        if not isinstance(last, (int, float)):
            return True
        wait = RETRY_FAILED_S if state.get("last_error") else cfg["refresh_hours"] * 3600
        return now - last >= wait

    async def run(self) -> None:
        await asyncio.sleep(3)
        while True:
            try:
                if self.due(time.time()):
                    await asyncio.to_thread(self.load, "automatic")
            except ClientListError:
                pass
            except Exception:  # noqa: BLE001
                log.exception("CRM client lists: refresh failed")
            await asyncio.sleep(CHECK_S)


CHECK_S = 60.0


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
