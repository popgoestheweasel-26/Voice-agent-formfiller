"""Deterministic assistant replies and guided-mode questions.

Replies are built from what the actions actually did, never written by the LLM, so the
assistant cannot claim a field was filled when it was not. This also saves an LLM call.
"""

from __future__ import annotations

from datetime import date

from ..schemas import FormSnapshot, Option
from .actions import UpdateResult

SPOKEN = {
    "fund_client": "client", "deal": "deal", "date": "date", "time": "time", "topic": "topic",
    "activity_format": "activity format", "companies": "companies discussed",
    "research": "research discussed", "corporate_access": "Corporate Access",
    "cc_internal_team": "Cc Internal Team", "notes": "notes", "files": "files",
}

MEETING_KIND_QUESTION = "Was the meeting in person or online?"

GUIDED_ORDER = ["fund_client", "activity_format", "topic", "datetime", "companies", "research", "notes"]

GUIDED_QUESTIONS = {
    "fund_client": "Who was the activity with? Tell me the fund client or company executive.",
    "activity_format": "Was it a call, an email, a meeting in person or online, a model, or bespoke?",
    "topic": "What was the topic?",
    "datetime": "Was it {when}, or a different date and time?",
    "companies": "Which companies were discussed? Say none if there were none.",
    "research": "Was any research discussed? Say none if not.",
    "notes": "Any notes, decisions or action items to add?",
}


def spoken_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%B')}"


def spoken_time(hhmm: str) -> str:
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except ValueError:
        return hhmm
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {suffix}" if m else f"{h12} {suffix}"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def describe_applied(res: UpdateResult, state: FormSnapshot) -> str:
    parts: list[str] = []
    for f in res.applied:
        if f == "fund_client" and state.fund_client:
            parts.append(f"the client to {state.fund_client.label}")
        elif f == "deal" and state.deal:
            parts.append(f"the deal to {state.deal.label}")
        elif f == "date":
            parts.append(f"the date to {spoken_date(state.date)}")
        elif f == "time":
            parts.append(f"the time to {spoken_time(state.time)}")
        elif f == "topic":
            parts.append(f"the topic to {state.topic}")
        elif f == "activity_format":
            parts.append(f"the format to {state.activity_format}")
        elif f in ("companies", "research"):
            added = res.added.get(f)
            parts.append(f"added {_join(added)} to {SPOKEN[f]}" if added else f"updated {SPOKEN[f]}")
        elif f in ("corporate_access", "cc_internal_team"):
            on = getattr(state, f)
            parts.append(f"{'ticked' if on else 'unticked'} {SPOKEN[f]}")
        elif f == "notes":
            parts.append("added notes")
    if not parts:
        return ""
    first = parts[0]
    lead = "I've " + ("set " if not first.startswith(("added", "ticked", "unticked", "updated")) else "")
    return lead + _join(parts) + "."


def describe_problems(res: UpdateResult) -> list[str]:
    out = []
    for nf in res.not_found:
        out.append(f"I couldn't find {nf['heard']} in the {SPOKEN[nf['field']]} list, so I left it out.")
    for iv in res.invalid:
        if iv["field"] == "time" and "AM or PM" in (iv.get("reason") or ""):
            out.append(f"Was {iv['heard']} AM or PM?")
        elif iv["field"] == "activity_format" and iv.get("reason") == "in person or online?":
            out.append(MEETING_KIND_QUESTION)
        elif iv["field"] == "activity_format":
            out.append(f"{iv['heard']} isn't one of the activity formats, so I didn't change it.")
        else:
            out.append(f"I couldn't work out the {SPOKEN[iv['field']]} from '{iv['heard']}'.")
    for f in res.failed:
        out.append(f"Please check the {SPOKEN.get(f.get('field', ''), 'field')} manually; it could not be filled.")
    out.extend(a + "." for a in res.assumptions)
    return out


def clarification_question(field: str, heard: str, options: list[Option]) -> str:
    if len(options) == 1:  # a single weak match is never selected without a yes
        o = options[0]
        return f"I couldn't find {heard} exactly. Did you mean {o.label}{f', {o.sublabel}' if o.sublabel else ''}?"
    listed = "; ".join(f"{i}: {o.label}{f', {o.sublabel}' if o.sublabel else ''}" for i, o in enumerate(options, 1))
    what = "clients" if field == "fund_client" else ("deals" if field == "deal" else "items")
    return f"I found {len(options)} {what} matching {heard}. {listed}. Which one did you mean?"


def overwrite_question(field: str, current: str, proposed: str) -> str:
    if proposed == "remove it":
        return f"You added {current} to {SPOKEN[field]} yourself. Should I remove it?"
    return f"You entered the {SPOKEN[field]} yourself as {current}. Should I replace it with {proposed}?"


def review_summary(state: FormSnapshot, problems: list[dict]) -> str:
    bits = []
    if state.fund_client:
        bits.append(f"client {state.fund_client.label}")
    if state.activity_format:
        bits.append(f"{state.activity_format.lower()} on {spoken_date(state.date)} at {spoken_time(state.time)}")
    if state.topic:
        bits.append(f"topic {state.topic}")
    if state.companies:
        bits.append(f"{len(state.companies)} compan{'y' if len(state.companies) == 1 else 'ies'}")
    if state.research:
        bits.append(f"{len(state.research)} research item{'' if len(state.research) == 1 else 's'}")
    if state.corporate_access:
        bits.append("corporate access")
    if state.notes_text:
        bits.append("notes")
    head = "I've opened the review: " + _join(bits) + "." if bits else "I've opened the review."
    if problems:
        return head + " Before saving, please fix: " + _join([f"{p['label']} ({p['problem']})" for p in problems]) + "."
    return head + " Shall I save it? Say yes, save it, or tell me what to change."
