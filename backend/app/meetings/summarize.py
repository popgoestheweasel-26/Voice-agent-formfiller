"""Meeting summary with the local Ollama model, checked against the transcript.

Pipeline (adaptive to length):
- Short meeting (fits one part): ONE model call returns the whole structured summary.
- Long meeting: the transcript is cut into parts that fit the model's context. Each part gets
  one call that returns structured notes (topics, decisions, proposals, action items,
  questions, important notes). Parts are merged in code (no merge call), and one small call
  writes the title and overview from the merged notes. Parts are summarised in the
  background while the meeting is still being recorded and cached, so at the end only the
  last part is left.
- Every statement is then checked against the transcript by `verify.py` (no model call):
  unsupported statements are removed, decisions without agreement become proposals, and
  owners and deadlines that were not said become "not specified".

The model's context size is the same as the form assistant's (OLLAMA_NUM_CTX), so the
loaded model is reused as it is: Ollama reloads a model whenever the context size changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable, Protocol

from pydantic import BaseModel, Field, ValidationError, field_validator

from ..providers.base import ProviderError
from .verify import Verifier, raises_question, requested_tasks, similar

log = logging.getLogger("meetings")

PROMPT_VERSION = "3"     # part of the cache key: change it when the prompts change
SUMMARY_VERSION = 2
MAX_TEXT = 400
CONTEXT_LINES = 3        # lines of the previous part shown (for context only) before each part
PART_OUTPUT_TOKENS = 1000
OVERVIEW_OUTPUT_TOKENS = 300
# Sizes on the safe side: on the test meetings Ollama (qwen2.5) counted about 4.3 characters
# per prompt token and about 400 tokens for the fixed instructions, so parts never overflow.
PROMPT_TOKENS = 450      # system prompt + instructions
CHARS_PER_TOKEN = 3.6    # English transcript text

Progress = Callable[[int, int], Awaitable[None]]


def _clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:MAX_TEXT]


def _str_list(v: Any, cap: int) -> list[str]:
    if not isinstance(v, list):
        return []
    out: list[str] = []
    for x in v:
        x = _clean(x)
        if x and x.lower() not in ("none", "n/a", "-", "nothing") and x.lower() not in (o.lower() for o in out):
            out.append(x)
    return out[:cap]


class Topic(BaseModel):
    title: str = ""
    points: list[str] = Field(default_factory=list)

    @field_validator("title", mode="before")
    @classmethod
    def _t(cls, v: Any) -> str:
        return _clean(v)[:120]

    @field_validator("points", mode="before")
    @classmethod
    def _p(cls, v: Any) -> list[str]:
        return _str_list(v, 8)


class Task(BaseModel):
    task: str = ""
    owner: str | None = None
    deadline: str | None = None

    @field_validator("task", "owner", "deadline", mode="before")
    @classmethod
    def _c(cls, v: Any) -> Any:
        v = _clean(v)
        return None if v.lower() in ("", "none", "null", "n/a", "not stated", "not specified", "unknown", "-") else v


class PartNotes(BaseModel):
    """What the model returns for one part (and, for a short meeting, the whole meeting)."""
    title: str = ""
    overview: str = ""
    outcome: str = ""
    topics: list[Topic] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    proposals: list[str] = Field(default_factory=list)
    action_items: list[Task] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @field_validator("title", "overview", "outcome", mode="before")
    @classmethod
    def _t(cls, v: Any) -> str:
        return _clean(v)

    @field_validator("decisions", "proposals", "questions", "notes", mode="before")
    @classmethod
    def _l(cls, v: Any) -> list[str]:
        return _str_list(v, 12)

    @field_validator("topics", "action_items", mode="before")
    @classmethod
    def _o(cls, v: Any) -> list:
        return [x for x in v if isinstance(x, dict)][:12] if isinstance(v, list) else []


def _schema(with_overview: bool) -> dict:
    s_list = {"type": "array", "items": {"type": "string"}}
    props: dict[str, Any] = {
        "topics": {"type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "points": s_list}, "required": ["title", "points"]}},
        "decisions": s_list,
        "proposals": s_list,
        "action_items": {"type": "array", "items": {"type": "object", "properties": {
            "task": {"type": "string"}, "owner": {"type": ["string", "null"]}, "deadline": {"type": ["string", "null"]}},
            "required": ["task", "owner", "deadline"]}},
        "questions": s_list,
        "notes": s_list,
    }
    if with_overview:
        props = {"title": {"type": "string"}, "overview": {"type": "string"}, "outcome": {"type": "string"}, **props}
    return {"type": "object", "properties": props, "required": list(props)}


def _overview_schema() -> dict:
    return {"type": "object", "properties": {"title": {"type": "string"}, "overview": {"type": "string"},
                                             "outcome": {"type": "string"}},
            "required": ["title", "overview", "outcome"]}


SYSTEM = """You write accurate meeting notes from a speech-recognition transcript.
Rules:
- Use only what the transcript says. Never add names, numbers, dates, owners, deadlines, decisions or tasks that were not said.
- Keep names, numbers, product names and technical terms exactly as said. Drop filler words and repetition.
- decisions: only what the speakers clearly agreed or confirmed. Ideas, suggestions and options that were only discussed go in proposals.
- action_items: only tasks someone was asked to do or said they would do. owner: the person named for that task, else null; never guess it from who spoke. deadline: only a deadline that was said, in the speaker's words, else null.
- questions: only questions the speakers asked or said were unresolved, and not answered. Never turn a stated fact into a question.
- notes: important figures, dates, risks or concerns that are not already in another list.
- topics: the discussion grouped into a few topics, each with short points in the order discussed.
- Short, plain, factual sentences. Never repeat the same information in two lists. Leave a list empty if nothing fits.
- [unclear] marks speech that could not be understood: never guess what was said there.
Answer only with JSON."""

WHOLE_TASK = """Write notes for the whole meeting above.
title: a short title (max 8 words). overview: 1-3 sentences on what the meeting was about and why.
outcome: the overall result, only if the speakers clearly reached one; otherwise "".
At most 5 topics with at most 4 points each."""

PART_TASK = """Write notes for this part of the meeting only (part {i} of {n}). Lines before it are for context only.
At most 4 topics with at most 4 points each."""

OVERVIEW_TASK = """These are verified notes of one meeting. Write:
title: a short title (max 8 words).
overview: 1-3 sentences on what the meeting was about and why. Use only these notes.
outcome: the overall result in one sentence, only if the decisions show one; otherwise ""."""

_FILLER = re.compile(r"\b(?:um+|uh+|erm+|hmm+|uh-huh|mm-hmm)\b[,.]?\s*", re.IGNORECASE)


class JsonLLM(Protocol):
    model: str

    async def complete_json(self, system: str, user: str, schema: dict, **kw: Any) -> str: ...


class PartCache(Protocol):
    def get_part(self, meeting_id: str, key: str) -> dict | None: ...
    def put_part(self, meeting_id: str, key: str, value: dict) -> None: ...


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def prompt_lines(segments: list[dict]) -> list[tuple[int, str]]:
    """(segment idx, '[n] text') with filler words removed; n counts from 1."""
    out = []
    for s in segments:
        text = _FILLER.sub("", str(s.get("text", ""))).strip()
        if text:
            out.append((int(s["idx"]), f"[{int(s['idx']) + 1}] {text}"))
    return out


def chunk_budget(num_ctx: int) -> int:
    """Characters of transcript per call: what is left of the context after the prompt and the answer."""
    return max(1500, int((num_ctx - PROMPT_TOKENS - PART_OUTPUT_TOKENS) * CHARS_PER_TOKEN))


def split_parts(lines: list[tuple[int, str]], max_chars: int) -> list[list[tuple[int, str]]]:
    """Consecutive lines, greedily, up to max_chars each. Deterministic: the parts of a growing
    transcript stay the same, except the last, so finished parts can be cached."""
    parts: list[list[tuple[int, str]]] = []
    cur: list[tuple[int, str]] = []
    size = 0
    for idx, line in lines:
        line = line[:max_chars]
        if cur and size + len(line) + 1 > max_chars:
            parts.append(cur)
            cur, size = [], 0
        cur.append((idx, line))
        size += len(line) + 1
    if cur:
        parts.append(cur)
    return parts


def _part_prompt(parts: list[list[tuple[int, str]]], i: int) -> str:
    n = len(parts)
    if n == 1:
        return "Transcript:\n" + "\n".join(t for _, t in parts[0]) + "\n\n---\n" + WHOLE_TASK
    context = parts[i - 1][-CONTEXT_LINES:] if i else []
    head = ("Earlier (context only):\n" + "\n".join(t for _, t in context) + "\n\n") if context else ""
    return (head + f"Transcript, part {i + 1} of {n}:\n" + "\n".join(t for _, t in parts[i]) + "\n\n---\n"
            + PART_TASK.format(i=i + 1, n=n))


def _cache_key(model: str, num_ctx: int, prompt: str) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}|{model}|{num_ctx}|{prompt}".encode()).hexdigest()[:32]


async def _ask(llm: JsonLLM, user: str, schema: dict, num_ctx: int, num_predict: int, timeout_s: float) -> dict:
    last: Exception | None = None
    for _ in range(2):  # one retry on malformed output
        raw = await llm.complete_json(SYSTEM, user, schema, num_ctx=num_ctx, num_predict=num_predict, timeout_s=timeout_s)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise TypeError("not an object")
            return data
        except (json.JSONDecodeError, TypeError) as e:
            last = e
            log.warning("summary output was not valid JSON; retrying")
    raise ProviderError(f"The language model did not return a usable summary ({last.__class__.__name__})")


async def part_notes(llm: JsonLLM, parts: list[list[tuple[int, str]]], i: int, *, num_ctx: int, timeout_s: float,
                     cache: PartCache | None = None, meeting_id: str = "") -> PartNotes:
    """Notes for part i: from the cache when this exact part was already done (e.g. during the
    meeting, or before a retry), otherwise one model call."""
    prompt = _part_prompt(parts, i)
    key = _cache_key(getattr(llm, "model", ""), num_ctx, prompt)
    if cache is not None and (hit := cache.get_part(meeting_id, key)) is not None:
        try:
            return PartNotes.model_validate(hit)
        except ValidationError:
            pass
    data = await _ask(llm, prompt, _schema(len(parts) == 1), num_ctx, PART_OUTPUT_TOKENS, timeout_s)
    try:
        notes = PartNotes.model_validate(data)
    except ValidationError as e:
        raise ProviderError("The language model did not return a usable summary (ValidationError)") from e
    if cache is not None:
        cache.put_part(meeting_id, key, notes.model_dump())
    return notes


# ---------------------------------------------------------------- merging
def _dedupe(items: list[dict], key: str = "text", against: list[dict] | None = None, threshold: float = 0.75) -> list[dict]:
    out: list[dict] = []
    for it in items:
        if any(similar(it[key], o[key]) >= threshold for o in (against or [])):
            continue
        match = next((o for o in out if similar(it[key], o[key]) >= threshold), None)
        if match is None:
            out.append(it)
        else:  # same statement twice (e.g. from two parts): keep one, with all its evidence
            match["lines"] = sorted(set(match["lines"]) | set(it["lines"]))
            for f in ("owner", "deadline"):
                if f in match and not match[f] and it.get(f):
                    match[f] = it[f]
    return out


def _merge_topics(topics: list[dict]) -> list[dict]:
    out: list[dict] = []
    for t in topics:
        match = next((o for o in out if o["title"].lower() == t["title"].lower()
                      or similar(o["title"], t["title"]) >= 0.8), None)
        if match is None:
            out.append({"title": t["title"], "points": list(t["points"])})
        else:
            match["points"].extend(t["points"])
    for t in out:
        t["points"] = _dedupe(t["points"])
    return [t for t in out if t["points"]]


def _fallback_overview(topics: list[dict]) -> str:
    names = [t["title"] for t in topics if t["title"]][:5]
    if not names:
        return ""
    return "The meeting covered " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]) + "."


_DECIDED_WORDS = re.compile(r"\b(decided|agreed|approved|confirmed|finali[sz]ed|settled|concluded)\b", re.IGNORECASE)


async def summarize(segments: list[dict], llm: JsonLLM, *, num_ctx: int = 4096, timeout_s: float = 900,
                    on_progress: Progress | None = None, cache: PartCache | None = None,
                    meeting_id: str = "") -> dict:
    """The verified summary as a dict (see `empty_summary` for the shape)."""
    started = time.monotonic()
    segments = [dict(s, idx=int(s.get("idx", i))) for i, s in enumerate(segments)]
    lines = prompt_lines(segments)
    if not lines or all(t.endswith("[unclear]") for _, t in lines):
        out = empty_summary()
        out["overview"] = "No clear speech was captured in this recording."
        return out
    parts = split_parts(lines, chunk_budget(num_ctx))
    n = len(parts)
    total = n + (1 if n > 1 else 0)

    raw: list[PartNotes] = []
    for i in range(n):
        if on_progress:
            await on_progress(i, total)
        raw.append(await part_notes(llm, parts, i, num_ctx=num_ctx, timeout_s=timeout_s, cache=cache, meeting_id=meeting_id))

    v = Verifier(segments)
    topics: list[dict] = []
    decisions: list[dict] = []
    proposals: list[dict] = []
    tasks: list[dict] = []
    questions: list[dict] = []
    notes: list[dict] = []
    for p in raw:
        for t in p.topics:
            pts = v.statements("topics", t.points, 0.5)
            if pts:
                topics.append({"title": v.free_text("topics", t.title, label=True) or "Discussion", "points": pts})
        d, downgraded = v.decisions(p.decisions)
        decisions += d
        proposals += downgraded + v.statements("proposals", p.proposals, 0.5)
        tasks += v.action_items([a.model_dump() for a in p.action_items])
        questions += v.statements("questions", p.questions, 0.5, cue=raises_question,
                                 cue_reason="nobody asked it or left it open")
        notes += v.statements("notes", p.notes, 0.5)

    # Tasks asked for in so many words ("Vikram, can you … by Friday?") are kept even when the
    # model missed them. They are the speaker's own words, so they need no further check.
    # When the model has the same task, they fill in an owner or deadline it left out or got
    # wrong (it often rewrites "by Tuesday" as a date, which the check then removes).
    for r in requested_tasks(segments, vague=True):
        if r.get("vague"):  # "Anita, could you take that?": only names the owner of the same lines' task
            same = next((t for t in tasks if r["lines"][0] in t["lines"] and not t.get("owner")), None)
            if same is not None:
                same["owner"] = r["owner"]
                v.report.change("action_items", same["task"], f"owner '{r['owner']}' taken from the words said")
            continue
        same = next((t for t in tasks if similar(r["task"], t["task"]) >= 0.5 or r["lines"][0] in t["lines"]), None)
        if same is None:
            tasks.append(r)
            continue
        same["lines"] = sorted(set(same["lines"]) | set(r["lines"]))
        for f in ("owner", "deadline"):
            if not same.get(f) and r.get(f):
                same[f] = r[f]
                v.report.change("action_items", same["task"], f"{f} '{r[f]}' taken from the words said")
    for t in tasks:  # "Anita: Fix the Android crash" -> "Fix the Android crash"
        if t.get("owner") and t["task"].lower().startswith(t["owner"].lower() + ":"):
            rest = t["task"][len(t["owner"]) + 1:].strip()
            t["task"] = rest[:1].upper() + rest[1:] if rest else t["task"]

    decisions = _dedupe(decisions)
    tasks = _dedupe(tasks, key="task", threshold=0.7)
    # A task without an owner that restates a decision ("move the release") is the decision.
    tasks = [t for t in tasks if t.get("owner") or not any(similar(t["task"], d["text"]) >= 0.5 for d in decisions)]
    # An assigned task the model also wrote as a decision is an action item, not a proposal.
    proposals = _dedupe(proposals, against=decisions + [{"text": t["task"]} for t in tasks])
    proposals = v.put_forward(proposals)
    # Say where a downgraded decision really ended up.
    shown = {p["text"] for p in proposals}
    removed = {r["text"] for r in v.report.removed}
    for c in list(v.report.changed):
        if c["section"] == "decisions" and c["text"] not in shown:
            if c["text"] in removed:
                v.report.changed.remove(c)
            elif any(similar(c["text"], t["task"]) >= 0.75 for t in tasks):
                c["change"] = "it is a task, so it is listed under action items"
    questions = _dedupe(questions, against=decisions)
    notes = _dedupe(notes, against=decisions + proposals + questions + [{"text": t["task"]} for t in tasks])
    topics = _merge_topics(topics)

    if n == 1:
        head = raw[0]
    else:
        if on_progress:
            await on_progress(n, total)
        digest = {"topics": [{"title": t["title"], "points": [p["text"] for p in t["points"][:4]]} for t in topics[:10]],
                  "decisions": [d["text"] for d in decisions[:10]]}
        data = await _ask(llm, "Notes:\n" + json.dumps(digest, ensure_ascii=False) + "\n\n---\n" + OVERVIEW_TASK,
                          _overview_schema(), num_ctx, OVERVIEW_OUTPUT_TOKENS, timeout_s)
        head = PartNotes.model_validate({k: data.get(k, "") for k in ("title", "overview", "outcome")})

    overview = v.free_text("overview", head.overview)
    if overview and _DECIDED_WORDS.search(overview) and not decisions:
        v.report.drop("overview", overview, "it says something was decided, but no decision was recorded")
        overview = ""
    outcome = v.free_text("outcome", head.outcome) if decisions else ""
    if outcome:  # a conclusion is a claim: each sentence of it must be supported
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", outcome):
            if (f := v.check(sentence, 0.5)).ok:
                kept.append(sentence)
            else:
                v.report.drop("outcome", sentence, f.reason)
        outcome = " ".join(kept)
    if head.outcome and not decisions:
        v.report.change("outcome", head.outcome, "no decision was recorded, so no outcome is stated")

    out = {
        **empty_summary(),
        "title": v.free_text("title", head.title, label=True)[:120],
        "overview": overview or _fallback_overview(topics),
        "outcome": outcome or None,
        "topics": topics[:10],
        "decisions": decisions[:20],
        "proposals": proposals[:20],
        "action_items": tasks[:30],
        "questions": questions[:20],
        "notes": notes[:15],
        "model": getattr(llm, "model", ""),
        "parts": n,
        "seconds": round(time.monotonic() - started, 1),
    }
    # "kept" = the checked statements the user sees.
    v.report.kept = (sum(len(t["points"]) for t in out["topics"]) + len(out["action_items"])
                     + sum(len(out[k]) for k in ("decisions", "proposals", "questions", "notes")))
    out["check"] = v.report.as_dict()
    return out


def empty_summary() -> dict:
    return {"version": SUMMARY_VERSION, "title": "", "overview": "", "outcome": None, "topics": [], "decisions": [],
            "proposals": [], "action_items": [], "questions": [], "notes": [],
            "check": {"kept": 0, "removed": [], "changed": []}, "model": "", "parts": 0, "seconds": 0.0,
            "edited": False, "warnings": []}


def upgrade(summary: dict | None) -> dict | None:
    """Summaries saved before version 2 (key_points, decisions as text, owner/due) in the new shape."""
    if not summary or summary.get("version") == SUMMARY_VERSION:
        return summary
    out = empty_summary()
    out.update(title=summary.get("title", ""), overview=summary.get("overview", ""))
    if summary.get("key_points"):
        out["topics"] = [{"title": "Discussion", "points": [{"text": p, "lines": []} for p in summary["key_points"]]}]
    out["decisions"] = [{"text": d, "lines": []} for d in summary.get("decisions", [])]
    out["questions"] = [{"text": q, "lines": []} for q in summary.get("open_questions", [])]
    out["action_items"] = [{"task": a.get("task", ""), "owner": a.get("owner"), "deadline": a.get("due"),
                            "status": "Agreed", "lines": []} for a in summary.get("action_items", [])]
    out["warnings"] = ["Written by an earlier version without the transcript check. Press Summarise again to check it."]
    return out


# ------------------------------------------------------------ manual edits
class _EditItem(BaseModel):
    text: str
    lines: list[int] = Field(default_factory=list)


class _EditTask(BaseModel):
    task: str
    owner: str | None = None
    deadline: str | None = None
    status: str = "Agreed"
    lines: list[int] = Field(default_factory=list)


class _EditTopic(BaseModel):
    title: str = ""
    points: list[_EditItem] = Field(default_factory=list)


class EditedSummary(BaseModel):
    """A summary changed by hand in the browser. Kept as typed; marked as edited."""
    title: str = Field("", max_length=200)
    overview: str = Field("", max_length=3000)
    outcome: str | None = Field(None, max_length=2000)
    topics: list[_EditTopic] = Field(default_factory=list, max_length=30)
    decisions: list[_EditItem] = Field(default_factory=list, max_length=60)
    proposals: list[_EditItem] = Field(default_factory=list, max_length=60)
    action_items: list[_EditTask] = Field(default_factory=list, max_length=60)
    questions: list[_EditItem] = Field(default_factory=list, max_length=60)
    notes: list[_EditItem] = Field(default_factory=list, max_length=60)


def apply_edit(current: dict, edit: EditedSummary) -> dict:
    out = {**(upgrade(current) or empty_summary()), **edit.model_dump(), "edited": True}
    out["topics"] = [t for t in out["topics"] if t["points"] or t["title"]]
    for key in ("decisions", "proposals", "questions", "notes"):
        out[key] = [x for x in out[key] if x["text"].strip()]
    out["action_items"] = [a for a in out["action_items"] if a["task"].strip()]
    return out
