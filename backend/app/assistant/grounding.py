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
from ..form_spec import ACTIVITY_FORMATS, GENERIC_MEETING
from datetime import date

_STOP = {
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with", "about", "from",
    "we", "i", "they", "he", "she", "it", "was", "were", "is", "are", "be", "been", "had", "have",
    "has", "that", "this", "their", "our", "my", "his", "her", "its", "also", "will", "would",
    "should", "can", "could", "do", "did", "so", "then", "there", "them", "us", "me", "by", "as",
    "regarding", "re", "some", "any", "all", "very", "just", "into", "up", "out", "over", "next",
}

# Words that name exactly one format. A word that could mean two (a plain "meeting") is not
# here: see GENERIC_MEETING. "model" alone is too common ("their business model"), so only
# phrases that name the Model activity itself count.
FORMAT_WORDS: dict[str, tuple[str, ...]] = {
    "Call": ("call", "called", "phone", "phoned", "rang", "dialled", "dialed", "phone call", "conference call"),
    "Email": ("email", "e-mail", "emailed", "mail", "mailed"),
    "Meeting In-Person": ("in person", "face to face", "visited", "office visit", "at their office",
                          "at our office", "at his office", "at her office"),
    "Meeting Online": ("online", "video", "video call", "zoom", "teams", "webex", "google meet", "virtual", "skype"),
    "Model": ("the model", "a model", "our model", "model update", "model review", "model request",
              "model activity", "format model", "format to model", "format is model"),
    "Bespoke": ("bespoke",),
}
MEETING_KINDS = ("Meeting In-Person", "Meeting Online")
# "a video call" / "a Zoom call" is an online meeting, not a phone call.
_ONLINE_CALL = re.compile(r" (video|zoom|teams|webex|skype|online|virtual) calls? ")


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
    text = _ONLINE_CALL.sub(r" \1 ", text)
    found = [f for f, ws in FORMAT_WORDS.items() if any(f" {normalize(w)} " in text for w in ws)]
    # A plain "meeting" names both kinds, so a caller never gets a single one from it.
    if not any(k in found for k in MEETING_KINDS) and any(f" {w} " in text for w in GENERIC_MEETING):
        found += list(MEETING_KINDS)
    return found


def meeting_kind_unclear(utterance: str) -> bool:
    """The user said there was a meeting but not whether it was in person or online."""
    found = formats_mentioned(utterance)
    return all(k in found for k in MEETING_KINDS)


def grounded_format(value: str, utterance: str) -> bool:
    fmt = next((f for f in ACTIVITY_FORMATS if f.lower() == value.strip().lower()), None)
    if fmt in MEETING_KINDS and meeting_kind_unclear(utterance):
        return False  # "meeting" alone does not say which kind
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
