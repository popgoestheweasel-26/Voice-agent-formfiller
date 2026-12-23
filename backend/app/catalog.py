"""Option catalog search and name resolution.

Voice gives us a name as heard ("XYZ Finanse", "John Smith at Northwind"). Autocomplete
fields may only hold real options, so every name goes through `resolve`, which returns
exactly one of: a confident match, a list of candidates to ask the user about, or nothing.
It never makes an option up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Iterable, Literal

from .schemas import Option

_SUFFIXES = {
    "inc", "ltd", "llc", "plc", "corp", "corporation", "co", "company", "limited",
    "group", "holdings", "sa", "ag", "nv", "lp", "llp",
}
_STOPWORDS = {"at", "from", "of", "the", "with", "and", "a", "an", "for", "in", "on", "s"}

STRONG = 0.80      # at or above: a confident match on its own
MIN_SCORE = 0.55   # below: not considered a candidate at all
CLEAR_LEAD = 0.10  # a strong match must lead the runner-up by this much


def normalize(text: str) -> str:
    t = text.lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def core_tokens(text: str) -> list[str]:
    return [w for w in normalize(text).split() if w not in _SUFFIXES and w not in _STOPWORDS]


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def score_text(query: str, candidate: str) -> float:
    """Similarity in [0, 1] between what was heard and one candidate string."""
    q_norm, c_norm = normalize(query), normalize(candidate)
    if not q_norm or not c_norm:
        return 0.0
    if q_norm == c_norm:
        return 1.0
    qs, cs = set(core_tokens(query)), set(core_tokens(candidate))
    if qs and qs == cs:
        return 0.97
    best = _ratio(q_norm, c_norm) * 0.9
    if qs and cs:
        # How well each spoken token is covered by some candidate token (handles typos),
        # weighted by how much of the candidate the query accounts for.
        sims = [max(_ratio(qt, ct) for ct in cs) for qt in qs]
        cover = sum(sims) / len(sims)
        if min(sims) >= 0.75:
            best = max(best, cover * (0.85 + 0.1 * min(1.0, len(qs) / len(cs))))
        else:
            best = max(best, cover * 0.75)
    return round(min(best, 0.99), 4)


@dataclass(frozen=True)
class CatalogOption:
    id: str
    kind: str
    label: str
    sublabel: str | None = None
    aliases: tuple[str, ...] = ()

    def to_option(self) -> Option:
        return Option(id=self.id, label=self.label, sublabel=self.sublabel)

    def match_strings(self) -> list[str]:
        out = [self.label, *self.aliases]
        if self.sublabel:
            out.append(f"{self.label} {self.sublabel}")
        return out


@dataclass
class Scored:
    option: CatalogOption
    score: float


@dataclass
class Resolution:
    status: Literal["matched", "ambiguous", "not_found"]
    option: CatalogOption | None = None
    candidates: list[Scored] = field(default_factory=list)

    @property
    def confidence(self) -> float:
        return self.candidates[0].score if self.candidates else 0.0


class Catalog:
    def __init__(self, options: Iterable[CatalogOption]):
        self._by_kind: dict[str, list[CatalogOption]] = {}
        self._by_id: dict[str, CatalogOption] = {}
        for o in options:
            self._by_kind.setdefault(o.kind, []).append(o)
            self._by_id[o.id] = o

    def get(self, option_id: str, kind: str | None = None) -> CatalogOption | None:
        o = self._by_id.get(option_id)
        if o is None or (kind is not None and o.kind != kind):
            return None
        return o

    def search(self, kind: str, query: str, limit: int = 8) -> list[Scored]:
        options = self._by_kind.get(kind, [])
        query = (query or "").strip()
        if not query:
            return [Scored(o, 0.0) for o in sorted(options, key=lambda o: o.label)[:limit]]
        scored: list[Scored] = []
        for o in options:
            if query == o.id:
                s = 1.0
            else:
                s = max(score_text(query, m) for m in o.match_strings())
            if s >= MIN_SCORE:
                scored.append(Scored(o, s))
        scored.sort(key=lambda x: (-x.score, x.option.label))
        return scored[:limit]

    def resolve(self, kind: str, query: str) -> Resolution:
        scored = self.search(kind, query)
        return resolve_scored(scored)


def resolve_scored(scored: list[Scored]) -> Resolution:
    if not scored:
        return Resolution("not_found")
    exact = [s for s in scored if s.score >= 0.999]
    if len(exact) == 1:
        return Resolution("matched", exact[0].option, scored)
    if len(exact) > 1:
        return Resolution("ambiguous", None, exact)
    top = scored[0]
    runner_up = scored[1].score if len(scored) > 1 else 0.0
    if top.score >= STRONG and top.score - runner_up >= CLEAR_LEAD:
        return Resolution("matched", top.option, scored)
    # Several plausible options, or one weak one: ask, never guess.
    close = [s for s in scored if top.score - s.score < CLEAR_LEAD] or [top]
    return Resolution("ambiguous", None, close[:5])


def match_selected(selected: list[Option], query: str) -> Option | None:
    """Find which already-selected option the user means (for removals)."""
    query = (query or "").strip()
    best: tuple[float, Option | None] = (0.0, None)
    for o in selected:
        if query == o.id:
            return o
        s = max(score_text(query, o.label), score_text(query, o.display))
        if s > best[0]:
            best = (s, o)
    return best[1] if best[0] >= 0.6 else None
