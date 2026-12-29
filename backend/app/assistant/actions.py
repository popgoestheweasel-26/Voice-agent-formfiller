"""The allowlisted actions: the only things the assistant can do.

    update_activity_fields   fill/change form fields (values resolved against the catalog)
    request_clarification    record a question the user must answer before a value is used
    open_review              open the review screen
    submit_activity          save, only after review + unchanged form + explicit spoken yes
    set_interaction_mode     continuous / guided

Every action has a Pydantic argument model (extra keys rejected) and permission checks
here, in code. The LLM never calls these: the engine does, after validating the LLM's
extraction. There is no action that creates, deletes or edits catalog records, runs
queries or touches files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..catalog import STRONG, Catalog, Resolution, match_selected, resolve_named
from ..datetime_parse import resolve_date, resolve_time
from ..form_spec import ACTIVITY_FORMATS, FIELD_LABELS, TOPIC_MAX_CHARS, canonical_format, is_generic_meeting
from ..notes import sanitize_notes
from ..schemas import FormSnapshot, Option
from ..validation import fingerprint, missing_required, validate_snapshot
from .extraction import NameRef

ALLOWED_ACTIONS = (
    "update_activity_fields",
    "request_clarification",
    "open_review",
    "submit_activity",
    "set_interaction_mode",
)

KIND_OF = {"fund_client": "clients", "deal": "deals", "companies": "companies", "research": "research"}


class ActionDenied(Exception):
    pass


class FrontendPort(Protocol):
    def current_state(self) -> FormSnapshot: ...
    async def apply_patch(self, patch: dict) -> dict: ...
    async def request_action(self, action: str, payload: dict) -> dict: ...
    async def set_mode(self, mode: str) -> None: ...


# ----------------------------------------------------------------- arguments
class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UpdateArgs(_Args):
    fund_client: NameRef | None = None
    deal: str | None = None
    date: str | None = None
    time: str | None = None
    topic: str | None = None
    activity_format: str | None = None
    companies_add: list[str] = Field(default_factory=list)
    companies_remove: list[str] = Field(default_factory=list)
    research_add: list[str] = Field(default_factory=list)
    research_remove: list[str] = Field(default_factory=list)
    corporate_access: bool | None = None
    cc_internal_team: bool | None = None
    notes: str | None = None
    # Option ids the user picked in answer to a clarification (checked against the offer).
    choose: dict[str, str] = Field(default_factory=dict)
    # Manually edited fields the user agreed to overwrite.
    confirmed_overwrite: list[str] = Field(default_factory=list)
    # A ready patch the user already approved for overwrite (replayed as-is after checks).
    approved_patch: dict[str, Any] = Field(default_factory=dict)


class ClarifyArgs(_Args):
    field: Literal["fund_client", "deal", "companies", "research"]
    heard: str = Field(max_length=200)
    candidate_ids: list[str] = Field(min_length=1, max_length=6)  # 1 = a weak match: "did you mean X?"


class SubmitArgs(_Args):
    user_words: str = Field(max_length=1000)   # the user's own transcribed words
    after_save_prompt: bool = False             # the last question asked was "save it?"


class ModeArgs(_Args):
    mode: Literal["continuous", "guided"]


class NoArgs(_Args):
    pass


# ------------------------------------------------------------------ results
@dataclass
class UpdateResult:
    applied: list[str] = field(default_factory=list)          # field keys verified in the form
    clarifications: list[dict] = field(default_factory=list)  # {field, heard, candidates: [Option]}
    not_found: list[dict] = field(default_factory=list)       # {field, heard}
    invalid: list[dict] = field(default_factory=list)         # {field, heard, reason}
    overwrites: list[dict] = field(default_factory=list)      # {field, current, proposed, patch}
    assumptions: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    added: dict[str, list[str]] = field(default_factory=dict)  # labels added to list fields
    missing_required: list[str] = field(default_factory=list)


_SAVE_WORD = re.compile(r"\b(save|submit|confirm(ed)?|go ahead|log it|file it)\b", re.I)
_YES = re.compile(r"\b(yes|yeah|yep|sure|ok(ay)?|please|correct|do it|go ahead)\b", re.I)
_NEG = re.compile(r"\b(no|not|don'?t|do not|wait|hold on|stop|cancel|change|never|nope)\b", re.I)


def is_save_confirmation(words: str, after_save_prompt: bool) -> bool:
    """Unambiguous confirmation in the user's own words: no negation, and either a save
    verb ("yes, save it", "confirm") or a plain yes directly after the save question."""
    w = words.strip()
    if not w or _NEG.search(w):
        return False
    if _SAVE_WORD.search(w):
        return True
    return after_save_prompt and bool(_YES.search(w)) and len(w.split()) <= 6


def _match_format(value: str) -> str | None:
    return canonical_format(value)


def free_option(label: str) -> dict[str, Any]:
    label = " ".join(label.split())
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "item"
    return {"id": f"free:{slug}", "label": label, "sublabel": "Not in list"}


def _display(value: Any) -> str:
    if isinstance(value, dict):
        o = Option(**value)
        return o.display
    if isinstance(value, Option):
        return value.display
    return str(value)


# ----------------------------------------------------------------- executor
class ActionExecutor:
    def __init__(self, catalog: Catalog, port: FrontendPort, today: Callable[[], date], strict: bool = True):
        self.catalog = catalog
        self.port = port
        self.today = today
        self.strict = strict
        self.reviewed_fingerprint: str | None = None
        self.offered: dict[str, set[str]] = {}  # field -> option ids offered in clarifications

    async def run(self, name: str, raw_args: dict[str, Any] | None = None) -> Any:
        if name not in ALLOWED_ACTIONS:
            raise ActionDenied(f"action '{name}' is not allowed")
        model = {"update_activity_fields": UpdateArgs, "request_clarification": ClarifyArgs,
                 "open_review": NoArgs, "submit_activity": SubmitArgs, "set_interaction_mode": ModeArgs}[name]
        try:
            args = model.model_validate(raw_args or {})
        except ValidationError as e:
            raise ActionDenied(f"invalid arguments for {name}: {e.errors()[0]['msg']}") from e
        return await getattr(self, name)(args)

    # ------------------------------------------------------------ resolve
    def _resolve(self, kind: str, heard: str, qualifier: str | None = None) -> Resolution:
        r = resolve_named(self.catalog, kind, heard, qualifier)
        if not self.strict and r.status == "ambiguous" and all(c.score < STRONG for c in r.candidates):
            return Resolution("not_found")
        return r

    def _single(self, fld: str, heard: str, qualifier: str | None, proposed: dict, res: UpdateResult) -> None:
        r = self._resolve(KIND_OF[fld], heard, qualifier)
        if r.status == "matched" and r.option:
            proposed[fld] = r.option.to_option().model_dump()
        elif r.status == "ambiguous":
            res.clarifications.append({"field": fld, "heard": heard, "candidates": [c.option.to_option() for c in r.candidates]})
        elif not self.strict:
            proposed[fld] = free_option(heard)
        else:
            res.not_found.append({"field": fld, "heard": heard})

    # ----------------------------------------------------------- actions
    async def update_activity_fields(self, a: UpdateArgs) -> UpdateResult:
        state = self.port.current_state()
        res = UpdateResult()
        proposed: dict[str, Any] = dict(a.approved_patch)

        for fld, option_id in a.choose.items():
            kind = KIND_OF.get(fld)
            o = self.catalog.get(option_id, kind) if kind else None
            if o is None or option_id not in self.offered.get(fld, set()):
                raise ActionDenied(f"'{option_id}' was not offered for {fld}")
            if fld in ("companies", "research"):
                proposed.setdefault(f"{fld}_add", []).append(o.to_option().model_dump())
            else:
                proposed[fld] = o.to_option().model_dump()
            self.offered.pop(fld, None)

        if a.fund_client:
            self._single("fund_client", a.fund_client.name, a.fund_client.qualifier, proposed, res)
        if a.deal:
            self._single("deal", a.deal, None, proposed, res)
        for key in ("corporate_access", "cc_internal_team"):
            if getattr(a, key) is not None:
                proposed[key] = getattr(a, key)
        if a.date:
            p = resolve_date(a.date, self.today())
            if p.value:
                proposed["date"] = p.value
                if p.assumption:
                    res.assumptions.append(f"Date: {p.assumption}")
            else:
                res.invalid.append({"field": "date", "heard": a.date, "reason": p.error})
        if a.time:
            p = resolve_time(a.time)
            if p.value:
                proposed["time"] = p.value
            else:
                res.invalid.append({"field": "time", "heard": a.time, "reason": p.error})
        if a.topic:
            proposed["topic"] = a.topic.strip()[:TOPIC_MAX_CHARS]
        if a.activity_format:
            fmt = _match_format(a.activity_format)
            if fmt:
                proposed["activity_format"] = fmt
            elif is_generic_meeting(a.activity_format):
                # "meeting" is in person or online: never pick one, and never store it as free text
                res.invalid.append({"field": "activity_format", "heard": a.activity_format,
                                    "reason": "in person or online?"})
            elif not self.strict:
                proposed["activity_format"] = " ".join(a.activity_format.split())
            else:
                res.invalid.append({"field": "activity_format", "heard": a.activity_format,
                                    "reason": f"not one of {', '.join(ACTIVITY_FORMATS)}"})

        for fld in ("companies", "research"):
            selected = list(getattr(state, fld))
            ids = {o.id for o in selected} | {o["id"] for o in proposed.get(f"{fld}_add", [])}
            for heard in getattr(a, f"{fld}_add"):
                r = self._resolve(fld, heard)
                if r.status == "matched" and r.option:
                    if r.option.id in ids:
                        res.skipped.append(f"{r.option.label} is already in {FIELD_LABELS[fld]}")
                        continue
                    ids.add(r.option.id)
                    proposed.setdefault(f"{fld}_add", []).append(r.option.to_option().model_dump())
                elif r.status == "ambiguous":
                    res.clarifications.append({"field": fld, "heard": heard, "candidates": [c.option.to_option() for c in r.candidates]})
                elif not self.strict:
                    free = free_option(heard)
                    if free["id"] not in ids:
                        ids.add(free["id"])
                        proposed.setdefault(f"{fld}_add", []).append(free)
                else:
                    res.not_found.append({"field": fld, "heard": heard})
            for heard in getattr(a, f"{fld}_remove"):
                o = match_selected(selected, heard)
                if o:
                    proposed.setdefault(f"{fld}_remove", []).append(o.id)
                else:
                    res.skipped.append(f"'{heard}' is not in {FIELD_LABELS[fld]}")

        if a.notes:
            html = sanitize_notes(a.notes)
            if html:
                proposed["notes_html"] = html
                proposed["notes_mode"] = "append"

        patch = self._hold_manual_overwrites(state, proposed, set(a.confirmed_overwrite), res)
        if patch:
            outcome = await self.port.apply_patch(patch)
            res.applied = [f for f in outcome.get("applied_keys", outcome.get("applied", [])) if f in FIELD_LABELS]
            res.failed = outcome.get("failed", [])
            for fld in ("companies", "research"):
                labels = [o["label"] for o in patch.get(f"{fld}_add", [])]
                if labels and fld in res.applied:
                    res.added[fld] = labels
        res.missing_required = missing_required(self.port.current_state())
        return res

    def _hold_manual_overwrites(self, state: FormSnapshot, proposed: dict, confirmed: set[str], res: UpdateResult) -> dict:
        """Values the user typed themselves are not replaced without asking."""
        patch: dict[str, Any] = {}
        for key, value in proposed.items():
            fld = {"companies_remove": "companies", "research_remove": "research", "notes_html": "notes",
                   "notes_mode": "notes", "companies_add": "companies", "research_add": "research"}.get(key, key)
            manual = state.sources.get(fld) == "manual"
            current = getattr(state, fld, None) if fld in FormSnapshot.model_fields else None
            replaces = key in ("fund_client", "deal", "date", "time", "topic", "activity_format",
                               "corporate_access", "cc_internal_team", "companies_remove", "research_remove")
            differs = (current.model_dump() if isinstance(current, Option) else current) != value
            if manual and replaces and current not in (None, "", []) and differs and fld not in confirmed:
                if key in ("companies_remove", "research_remove"):
                    shown = ", ".join(o.label for o in current if o.id in value)
                    res.overwrites.append({"field": fld, "current": shown, "proposed": "remove it", "patch": {key: value}})
                else:
                    res.overwrites.append({"field": fld, "current": _display(current), "proposed": _display(value), "patch": {key: value}})
                continue
            patch[key] = value
        return patch

    async def request_clarification(self, a: ClarifyArgs) -> list[Option]:
        kind = KIND_OF[a.field]
        options = [self.catalog.get(i, kind) for i in a.candidate_ids]
        if any(o is None for o in options):
            raise ActionDenied("clarification candidates must be real options")
        self.offered[a.field] = set(a.candidate_ids)
        return [o.to_option() for o in options if o]

    async def open_review(self, _a: NoArgs) -> dict:
        state = self.port.current_state()
        problems = validate_snapshot(state, self.catalog, self.strict)
        await self.port.request_action("open_review", {"problems": problems})
        self.reviewed_fingerprint = fingerprint(self.port.current_state())
        return {"problems": problems, "missing_required": missing_required(state)}

    async def submit_activity(self, a: SubmitArgs) -> dict:
        state = self.port.current_state()
        if self.reviewed_fingerprint is None:
            return {"submitted": False, "reason": "review_required"}
        if fingerprint(state) != self.reviewed_fingerprint:
            self.reviewed_fingerprint = None
            return {"submitted": False, "reason": "changed_since_review"}
        problems = validate_snapshot(state, self.catalog, self.strict)
        if problems:
            return {"submitted": False, "reason": "problems", "problems": problems}
        if not is_save_confirmation(a.user_words, a.after_save_prompt):
            return {"submitted": False, "reason": "no_confirmation"}
        outcome = await self.port.request_action("submit", {})
        if outcome.get("ok"):
            self.reviewed_fingerprint = None
            return {"submitted": True, "id": outcome.get("id")}
        return {"submitted": False, "reason": "save_failed", "error": outcome.get("error", "")}

    async def set_interaction_mode(self, a: ModeArgs) -> dict:
        await self.port.set_mode(a.mode)
        return {"mode": a.mode}
