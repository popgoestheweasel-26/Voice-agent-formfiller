"""Form validation shared by the voice tools (review / submit) and the save endpoint."""

from __future__ import annotations

import hashlib
import json
import re

from .catalog import Catalog
from .form_spec import ACTIVITY_FORMATS, FIELD_LABELS, MAX_FILES, REQUIRED_FIELDS
from .schemas import FormSnapshot

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_snapshot(state: FormSnapshot, catalog: Catalog, strict: bool = True) -> list[dict]:
    """Return a list of problems: [{field, label, problem}]. Empty means ready to save.

    Relaxed mode (strict=False) accepts any input; only the file limit and a well-formed
    date/time (if given) are checked, as the storage needs them.
    """
    problems: list[dict] = []
    if not strict:
        if state.date and not _DATE.match(state.date):
            problems.append({"field": "date", "label": FIELD_LABELS["date"], "problem": "invalid date"})
        if state.time and not _TIME.match(state.time):
            problems.append({"field": "time", "label": FIELD_LABELS["time"], "problem": "invalid time"})
        if len(state.files) > MAX_FILES:
            problems.append({"field": "files", "label": FIELD_LABELS["files"], "problem": f"more than {MAX_FILES} files"})
        return problems

    def add(field: str, problem: str) -> None:
        problems.append({"field": field, "label": FIELD_LABELS[field], "problem": problem})

    if state.fund_client is None:
        add("fund_client", "required, not selected")
    elif catalog.get(state.fund_client.id, "clients") is None:
        add("fund_client", "value was typed but not selected from the list")

    if not state.activity_format:
        add("activity_format", "required, not selected")
    elif state.activity_format not in ACTIVITY_FORMATS:
        add("activity_format", f"'{state.activity_format}' is not an available option")

    if state.deal is not None and catalog.get(state.deal.id, "deals") is None:
        add("deal", "not a valid deal option")
    for c in state.companies:
        if catalog.get(c.id, "companies") is None:
            add("companies", f"'{c.label}' was not selected from the list")
    for r in state.research:
        if catalog.get(r.id, "research") is None:
            add("research", f"'{r.label}' was not selected from the list")
    if not _DATE.match(state.date or ""):
        add("date", "missing or invalid")
    if not _TIME.match(state.time or ""):
        add("time", "missing or invalid")
    if len(state.files) > MAX_FILES:
        add("files", f"more than {MAX_FILES} files selected")
    return problems


def missing_required(state: FormSnapshot) -> list[str]:
    missing = []
    for f in REQUIRED_FIELDS:
        value = getattr(state, f)
        if not value:
            missing.append(FIELD_LABELS[f])
    return missing


def fingerprint(state: FormSnapshot) -> str:
    """Identity of the form's content, used to tell whether it changed since review."""
    data = state.model_dump(exclude={"sources", "notes_text"})
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def summarize(state: FormSnapshot) -> dict:
    """Compact, model-friendly view of the form."""
    src = state.sources

    def mark(field: str, value):
        if src.get(field) == "default":
            return {"value": value, "note": "form default, not stated by the user"}
        return value

    return {
        "fund_client": state.fund_client.display if state.fund_client else None,
        "corporate_access": state.corporate_access,
        "deal": state.deal.display if state.deal else None,
        "date": mark("date", state.date or None),
        "time": mark("time", state.time or None),
        "topic": state.topic or None,
        "activity_format": mark("activity_format", state.activity_format or None),
        "companies": [c.display for c in state.companies],
        "research": [r.display for r in state.research],
        "cc_internal_team": state.cc_internal_team,
        "notes": (state.notes_text[:600] + "...") if len(state.notes_text) > 600 else (state.notes_text or None),
        "files": state.files,
    }
