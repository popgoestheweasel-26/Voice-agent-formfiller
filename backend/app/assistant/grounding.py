"""Grounding checks: a value the LLM extracted is used only if the user actually said it.

This enforces "never invent" and "never touch fields that were not mentioned" in code,
whatever the model outputs. Each check compares the value with the user's own words
(the utterance), never with the model's text.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..catalog import core_tokens, normalize
from ..datetime_parse import resolve_date, resolve_time
from ..form_spec import ACTIVITY_FORMATS
from datetime import date

_STOP = {
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with", "about", "from",
    "we", "i", "they", "he", "she", "it", "was", "were", "is", "are", "be", "been", "had", "have",
    "has", "that", "this", "their", "our", "my", "his", "her", "its", "also", "will", "would",
    "should", "can", "could", "do", "did", "so", "then", "there", "them", "us", "me", "by", "as",
    "regarding", "re", "some", "any", "all", "very", "just", "into", "up", "out", "over", "next",
}

FORMAT_WORDS: dict[str, tuple[str, ...]] = {
    "Call": ("call", "called", "phone", "phoned", "rang", "dialled", "dialed", "conference call"),
    "Meeting": ("meeting", "met", "meet", "in person", "face to face", "visited"),
    "Video Call": ("video", "zoom", "teams", "webex", "google meet", "video call"),
    "Conference": ("conference",),
    "Roadshow": ("roadshow", "road show"),
    "Email": ("email", "e-mail", "emailed", "mail"),
    "Event": ("event", "dinner", "seminar", "webinar"),
}


def words(text: str) -> list[str]:
    return [w for w in normalize(text).split() if w not in _STOP]


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _covered(token: str, source: set[str]) -> bool:
    if token in source:
        return True
    if len(token) <= 2:
        return False
    return any(_sim(token, s) >= 0.8 for s in source)


def coverage(value: str, source_text: str) -> float:
    """Share of the value's content words that occur (allowing typos) in the source."""
    v = words(value)
    if not v:
        return 0.0
    src = set(words(source_text)) | set(normalize(source_text).split())
    return sum(_covered(t, src) for t in v) / len(v)


def grounded_name(value: str, utterance: str) -> bool:
    toks = core_tokens(value) or normalize(value).split()
    if not toks:
        return False
    src = set(normalize(utterance).split())
    hit = sum(_covered(t, src) for t in toks)
    return hit == len(toks) or (len(toks) >= 3 and hit >= len(toks) - 1)


def _compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _ngrams(text: str, n_max: int = 5) -> list[str]:
    toks = re.findall(r"[A-Za-z0-9:.'/-]+", text)
    out = []
    for n in range(n_max, 0, -1):
        for i in range(len(toks) - n + 1):
            out.append(" ".join(toks[i:i + n]))
    return out


def grounded_date(value: str, utterance: str, today: date) -> bool:
    if _compact(value) and _compact(value) in _compact(utterance):
        return True
    target = resolve_date(value, today).value
    if not target:
        return False
    return any(resolve_date(g, today).value == target for g in _ngrams(utterance))


def grounded_time(value: str, utterance: str) -> bool:
    if _compact(value) and _compact(value) in _compact(utterance):
        return True
    target = resolve_time(value).value
    if not target:
        return False
    return any(resolve_time(g).value == target for g in _ngrams(utterance, 3))


_NAMING = re.compile(r" (?:client|company|fund|firm|deal|person|guy|lady|someone|something|business|record|account|one|thing) (?:called|named) ")


def formats_mentioned(utterance: str) -> list[str]:
    text = f" {normalize(utterance)} "
    # "a client called Shadow Fund" names something; it is not a phone call.
    text = _NAMING.sub(" ", text)
    found = [f for f, ws in FORMAT_WORDS.items() if any(f" {normalize(w)} " in text for w in ws)]
    # "conference call" is a call, not a conference
    if "Call" in found and "Conference" in found and " conference call " in text:
        found.remove("Conference")
    return found


def grounded_format(value: str, utterance: str) -> bool:
    fmt = next((f for f in ACTIVITY_FORMATS if f.lower() == value.strip().lower()), None)
    return fmt is not None and fmt in formats_mentioned(utterance)


def grounded_flag(field: str, utterance: str) -> bool:
    t = normalize(utterance)
    if field == "corporate_access":
        return "corporate access" in t or "corporate" in t.split()
    if field == "cc_internal_team":
        return bool(re.search(r"\b(cc|copy|copied|internal team|loop in)\b", t))
    return False


def grounded_text(value: str, utterance: str, threshold: float) -> bool:
    return coverage(value, utterance) >= threshold


def grounded_sentences(notes: str, utterance: str, threshold: float = 0.6) -> str | None:
    """Keep only the note sentences/bullets the user's words support; drop the rest."""
    pieces = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", notes) if p.strip()]
    kept = [p for p in pieces if coverage(p.lstrip("-*\u2022 "), utterance) >= threshold]
    if not kept:
        return None
    bullets = any(p.lstrip().startswith(("-", "*", "\u2022")) for p in kept)
    return "\n".join(kept) if bullets else " ".join(kept)
