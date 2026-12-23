"""Gemini function declarations and their handlers.

Field mapping happens here. Gemini extracts values from speech and calls
`update_activity_fields` with names as heard. Each value is resolved against the catalog,
date/time parsers or the fixed option list, turned into a patch of real option objects,
and applied in the browser. The browser applies it to React state and reports back what
actually changed. Anything that cannot be resolved goes back to the model as
`needs_clarification`, `not_found` or `invalid`, never into the form.
"""

from __future__ import annotations

import copy
import re
from datetime import date
from typing import Any, Awaitable, Callable, Protocol

from .catalog import STRONG, Catalog, Resolution, match_selected
from .datetime_parse import resolve_date, resolve_time
from .form_spec import (
    ACTIVITY_FORMATS, FIELD_LABELS, FORMAT_SYNONYMS, OPTION_KINDS, TOPIC_MAX_CHARS,
)
from .notes import sanitize_notes
from .schemas import FormSnapshot
from .validation import fingerprint, missing_required, summarize, validate_snapshot

CLEARABLE = ["fund_client", "deal", "topic", "companies", "research", "notes"]

# Gemini schema types are upper-case OpenAPI names.
_S = {"type": "STRING"}
_B = {"type": "BOOLEAN"}
_LIST = {"type": "ARRAY", "items": {"type": "STRING"}}

TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "name": "update_activity_fields",
        "behavior": "BLOCKING",
        "description": (
            "Fill or change Activity form fields from what the user said. Pass only the fields "
            "the user actually stated or changed; leave everything else out. Names may be given "
            "as heard: the server matches them to real options and reports any that need "
            "clarification. Never invent values."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "fund_client": {**_S, "description": "Fund client or company executive the activity was with, as named by the user. Not simply any company that was discussed."},
                "corporate_access": {**_B, "description": "Only when the user explicitly says corporate access applies (true) or does not (false)."},
                "tag_a_deal": {**_S, "description": "Deal the user wants tagged, as named."},
                "date": {**_S, "description": "Activity date: ISO YYYY-MM-DD, or the user's exact phrase such as 'yesterday', 'last Monday', '15th of January'."},
                "time": {**_S, "description": "Activity time: 24h HH:MM, or the user's phrase such as '3 pm'."},
                "topic": {**_S, "description": "Short meeting title in Title Case, from the user's words only."},
                "activity_format": {**_S, "enum": ACTIVITY_FORMATS, "description": "Activity format."},
                "companies_add": {**_LIST, "description": "Companies discussed to add, as named."},
                "companies_remove": {**_LIST, "description": "Companies to remove from Companies Discussed (e.g. when the user corrects a name)."},
                "research_add": {**_LIST, "description": "Research items discussed to add, as named or described."},
                "research_remove": {**_LIST, "description": "Research items to remove."},
                "cc_internal_team": {**_B, "description": "Only when the user explicitly asks to copy (true) or not copy (false) the internal team."},
                "notes_html": {**_S, "description": "Meeting notes as simple HTML (<p>, <ul>, <li>, <strong>). Preserve every fact, figure, date, decision and action item the user gave; fix grammar only; add nothing."},
                "notes_mode": {**_S, "enum": ["append", "replace"], "description": "append (default) adds to existing notes; replace only when the user asks to rewrite them."},
                "clear_fields": {"type": "ARRAY", "items": {"type": "STRING", "enum": CLEARABLE}, "description": "Fields the user explicitly asked to clear."},
            },
        },
    },
    {
        "name": "search_options",
        "behavior": "BLOCKING",
        "description": "Search the real options of an autocomplete field. Use to look up candidates before asking the user to choose, or when they ask what is available.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "field": {"type": "STRING", "enum": ["fund_client", "tag_a_deal", "companies", "research"]},
                "query": {**_S, "description": "Search text. Empty lists the first options."},
            },
            "required": ["field"],
        },
    },
    {
        "name": "get_form_state",
        "behavior": "BLOCKING",
        "description": "Read the form as it currently is, including manual edits by the user, and which required fields are missing.",
    },
    {
        "name": "flag_manual_attention",
        "behavior": "BLOCKING",
        "description": "Highlight a field the user must handle by hand (for example attaching files, or a value that cannot be matched).",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "field": {"type": "STRING", "enum": list(FIELD_LABELS)},
                "message": {**_S, "description": "Short instruction shown next to the field."},
            },
            "required": ["field", "message"],
        },
    },
    {
        "name": "set_interaction_mode",
        "behavior": "BLOCKING",
        "description": "Switch between continuous (free description) and guided (question by question) mode when the user asks.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"mode": {"type": "STRING", "enum": ["continuous", "guided"]}},
            "required": ["mode"],
        },
    },
    {
        "name": "open_review",
        "behavior": "BLOCKING",
        "description": "Open the review screen when the user is done or asks to review. Returns the summary and any problems to resolve.",
    },
    {
        "name": "submit_activity",
        "behavior": "BLOCKING",
        "description": (
            "Save the activity. Only after open_review, and only after the user has explicitly "
            "confirmed saving in their latest reply. Never on your own initiative."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "user_confirmation": {**_S, "description": "The user's exact words confirming the save."},
            },
            "required": ["user_confirmation"],
        },
    },
]

def build_tool_declarations(strict: bool) -> list[dict[str, Any]]:
    """Declarations for the session. Relaxed mode drops the fixed format list."""
    if strict:
        return TOOL_DECLARATIONS
    decls = copy.deepcopy(TOOL_DECLARATIONS)
    update = decls[0]
    update["description"] = (
        "Fill or change Activity form fields from what the user said. Pass only the fields "
        "the user actually stated or changed; leave everything else out. Pass names as heard: "
        "the server matches them to existing options where it can and otherwise keeps them as "
        "the user said them. Never invent values."
    )
    update["parameters"]["properties"]["activity_format"] = {
        **_S,
        "description": f"Activity format as the user said it. Known options: {ACTIVITY_FORMATS}; any other value is accepted.",
    }
    return decls


def free_option(label: str) -> dict[str, Any]:
    """A value that is not in the catalog, kept as the user said it (relaxed mode)."""
    label = " ".join(label.split())
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "item"
    return {"id": f"free:{slug}", "label": label, "sublabel": "Not in list"}


_AFFIRMATIVE = re.compile(
    r"\b(yes|yeah|yep|confirm(ed)?|save( it)?|submit( it)?|go ahead|looks good|that'?s (right|correct|fine)|correct|do it|please do|ok(ay)?)\b",
    re.I,
)
_NEGATIVE = re.compile(r"\b(no|not yet|don'?t|do not|wait|hold on|stop|change|cancel)\b", re.I)


class FrontendPort(Protocol):
    """What the tool handlers need from the browser side of the voice bridge."""

    def current_state(self) -> FormSnapshot: ...
    async def apply_patch(self, patch: dict) -> dict: ...
    async def request_action(self, action: str, payload: dict) -> dict: ...
    def user_speech_since_review(self) -> str: ...
    def mark_review_opened(self) -> None: ...
    def set_mode(self, mode: str) -> Awaitable[None]: ...


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _match_format(value: str) -> str | None:
    v = value.strip().lower()
    for f in ACTIVITY_FORMATS:
        if f.lower() == v:
            return f
    return FORMAT_SYNONYMS.get(v)


class ToolHandler:
    def __init__(self, catalog: Catalog, port: FrontendPort, today: Callable[[], date], strict: bool = True):
        self.catalog = catalog
        self.strict = strict
        self.port = port
        self.today = today
        self.reviewed_fingerprint: str | None = None

    async def handle(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        method = getattr(self, f"tool_{name}", None)
        if method is None:
            return {"error": f"unknown tool {name}"}
        try:
            return await method(**(args or {}))
        except TypeError as e:
            return {"error": f"bad arguments: {e}"}

    def _resolve(self, kind: str, heard: str) -> Resolution:
        r = self.catalog.resolve(kind, heard)
        # Relaxed mode: only ask when several options genuinely match; a weak guess is
        # not a match, so the value is kept as said.
        if not self.strict and r.status == "ambiguous" and all(c.score < STRONG for c in r.candidates):
            return Resolution("not_found")
        return r

    # ----------------------------------------------------------------- fill
    async def tool_update_activity_fields(self, **args: Any) -> dict[str, Any]:
        state = self.port.current_state()
        patch: dict[str, Any] = {}
        result: dict[str, Any] = {
            "needs_clarification": [], "not_found": [], "invalid": [], "assumptions": [], "skipped": [],
            "kept_as_said": [],
        }

        def single(field: str, kind: str, heard: str | None) -> None:
            if not heard:
                return
            r = self._resolve(kind, heard)
            if r.status == "matched" and r.option:
                patch[field] = r.option.to_option().model_dump()
            elif r.status == "not_found" and not self.strict:
                patch[field] = free_option(heard)
                result["kept_as_said"].append(f"{FIELD_LABELS[field]}: {heard}")
            elif r.status == "ambiguous":
                result["needs_clarification"].append({
                    "field": FIELD_LABELS[field], "heard": heard,
                    "candidates": [s.option.to_option().display for s in r.candidates],
                })
            else:
                result["not_found"].append({"field": FIELD_LABELS[field], "heard": heard})

        single("fund_client", "clients", _clean(args.get("fund_client")))
        single("deal", "deals", _clean(args.get("tag_a_deal")))

        for key in ("corporate_access", "cc_internal_team"):
            if isinstance(args.get(key), bool):
                patch[key] = args[key]

        if heard := _clean(args.get("date")):
            p = resolve_date(heard, self.today())
            if p.value:
                patch["date"] = p.value
                if p.assumption:
                    result["assumptions"].append(f"Date: {p.assumption}")
            else:
                result["invalid"].append({"field": "Date", "heard": heard, "reason": p.error})

        if heard := _clean(args.get("time")):
            p = resolve_time(heard)
            if p.value:
                patch["time"] = p.value
            else:
                result["invalid"].append({"field": "Time", "heard": heard, "reason": p.error})

        if topic := _clean(args.get("topic")):
            patch["topic"] = topic[:TOPIC_MAX_CHARS] if self.strict else topic

        if heard := _clean(args.get("activity_format")):
            fmt = _match_format(heard)
            if fmt:
                patch["activity_format"] = fmt
            elif not self.strict:
                patch["activity_format"] = " ".join(heard.split())
                result["kept_as_said"].append(f"Activity Format: {heard}")
            else:
                result["invalid"].append({
                    "field": "Activity Format", "heard": heard,
                    "reason": f"not an available option; choose one of {ACTIVITY_FORMATS}",
                })

        for field, kind in (("companies", "companies"), ("research", "research")):
            selected = list(getattr(state, field))
            selected_ids = {o.id for o in selected}
            selected_labels = {o.label.lower() for o in selected}
            to_add: list[dict] = []
            for heard in [h for h in (_clean(x) for x in args.get(f"{field}_add") or []) if h]:
                r = self._resolve(kind, heard)
                if r.status == "not_found" and not self.strict:
                    free = free_option(heard)
                    if free["id"] in selected_ids or free["label"].lower() in selected_labels:
                        result["skipped"].append(f"{free['label']} is already in {FIELD_LABELS[field]}")
                        continue
                    selected_ids.add(free["id"])
                    to_add.append(free)
                    result["kept_as_said"].append(f"{FIELD_LABELS[field]}: {heard}")
                elif r.status == "matched" and r.option:
                    if r.option.id in selected_ids:
                        result["skipped"].append(f"{r.option.label} is already in {FIELD_LABELS[field]}")
                        continue
                    selected_ids.add(r.option.id)
                    to_add.append(r.option.to_option().model_dump())
                elif r.status == "ambiguous":
                    result["needs_clarification"].append({
                        "field": FIELD_LABELS[field], "heard": heard,
                        "candidates": [s.option.to_option().display for s in r.candidates],
                    })
                else:
                    result["not_found"].append({"field": FIELD_LABELS[field], "heard": heard})
            to_remove: list[str] = []
            for heard in [h for h in (_clean(x) for x in args.get(f"{field}_remove") or []) if h]:
                o = match_selected(selected, heard)
                if o:
                    to_remove.append(o.id)
                else:
                    result["skipped"].append(f"'{heard}' is not currently in {FIELD_LABELS[field]}")
            if to_add:
                patch[f"{field}_add"] = to_add
            if to_remove:
                patch[f"{field}_remove"] = to_remove

        if notes := _clean(args.get("notes_html")):
            html = sanitize_notes(notes)
            if html:
                patch["notes_html"] = html
                patch["notes_mode"] = "replace" if args.get("notes_mode") == "replace" else "append"

        clear = [f for f in (args.get("clear_fields") or []) if f in CLEARABLE]
        if clear:
            patch["clear"] = clear

        if patch:
            applied = await self.port.apply_patch(patch)
            result["applied"] = applied.get("applied", [])
            if applied.get("failed"):
                result["failed"] = applied["failed"]
            if applied.get("error"):
                result["error"] = applied["error"]
        else:
            result["applied"] = []

        state = self.port.current_state()
        result["missing_required"] = missing_required(state)
        return {k: v for k, v in result.items() if v or k in ("applied", "missing_required")}

    # --------------------------------------------------------------- lookup
    async def tool_search_options(self, field: str, query: str = "") -> dict[str, Any]:
        kind = {"fund_client": "clients", "tag_a_deal": "deals"}.get(field, field)
        if kind not in OPTION_KINDS:
            return {"error": f"unknown field {field}"}
        matches = self.catalog.search(kind, query, limit=8)
        return {"matches": [m.option.to_option().display for m in matches]}

    async def tool_get_form_state(self) -> dict[str, Any]:
        state = self.port.current_state()
        return {"form": summarize(state), "missing_required": missing_required(state)}

    async def tool_flag_manual_attention(self, field: str, message: str) -> dict[str, Any]:
        await self.port.request_action("attention", {"field": field, "message": message})
        return {"flagged": FIELD_LABELS.get(field, field)}

    async def tool_set_interaction_mode(self, mode: str) -> dict[str, Any]:
        if mode not in ("continuous", "guided"):
            return {"error": "mode must be continuous or guided"}
        await self.port.set_mode(mode)
        return {"mode": mode}

    # ------------------------------------------------------- review/submit
    async def tool_open_review(self) -> dict[str, Any]:
        state = self.port.current_state()
        problems = validate_snapshot(state, self.catalog, self.strict)
        await self.port.request_action("open_review", {"problems": problems})
        self.reviewed_fingerprint = fingerprint(state)
        self.port.mark_review_opened()
        return {
            "review_open": True,
            "form": summarize(state),
            "problems": problems,
            "next": "Briefly summarise what is filled, mention any problems, and ask whether to save or change anything. Do not save until the user says so.",
        }

    async def tool_submit_activity(self, user_confirmation: str = "") -> dict[str, Any]:
        state = self.port.current_state()
        if self.reviewed_fingerprint is None:
            return {"submitted": False, "reason": "Call open_review first and let the user confirm."}
        if fingerprint(state) != self.reviewed_fingerprint:
            return {"submitted": False, "reason": "The form changed after the review. Call open_review again."}
        problems = validate_snapshot(state, self.catalog, self.strict)
        if problems:
            return {"submitted": False, "reason": "The form has problems to fix first.", "problems": problems}
        heard = self.port.user_speech_since_review()
        if not _AFFIRMATIVE.search(heard) or (_NEGATIVE.search(heard) and not _AFFIRMATIVE.search(heard[-80:])):
            return {
                "submitted": False,
                "reason": "No explicit confirmation from the user was heard after the review. Ask them to confirm.",
            }
        outcome = await self.port.request_action("submit", {"user_confirmation": user_confirmation})
        if outcome.get("ok"):
            self.reviewed_fingerprint = None
            return {"submitted": True, "activity_id": outcome.get("id")}
        return {"submitted": False, "reason": outcome.get("error", "the save failed")}
