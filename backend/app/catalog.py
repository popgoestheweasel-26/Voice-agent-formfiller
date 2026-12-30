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
from functools import lru_cache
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


# Names are compared many thousands of times per utterance once the CRM's client list is loaded
# (3,500+ names): the same words and names come back again and again, so their normalised forms
# and word-to-word scores are kept (pure functions of their text; the caches are bounded).
@lru_cache(maxsize=1 << 16)
def normalize(text: str) -> str:
    t = text.lower().replace("&", " and ")
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def core_tokens(text: str) -> list[str]:
    return list(_core(text))


@lru_cache(maxsize=1 << 16)
def _core(text: str) -> tuple[str, ...]:
    return tuple(w for w in normalize(text).split() if w not in _SUFFIXES and w not in _STOPWORDS)


@lru_cache(maxsize=1 << 18)
def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def score_text(query: str, candidate: str, floor: float = 0.0) -> float:
    """Similarity in [0, 1] between what was heard and one candidate string. With `floor`, a
    score that cannot reach it is not worked out exactly (the result is then below `floor`)."""
    q_norm, c_norm = normalize(query), normalize(candidate)
    if not q_norm or not c_norm:
        return 0.0
    if q_norm == c_norm:
        return 1.0
    qs, cs = set(_core(query)), set(_core(candidate))
    if qs and qs == cs:
        return 0.97
    best = 0.0
    if qs and cs:
        # How well each spoken token is covered by some candidate token (handles typos),
        # weighted by how much of the candidate the query accounts for.
        sims = [max(_ratio(qt, ct) for ct in cs) for qt in qs]
        cover = sum(sims) / len(sims)
        if min(sims) >= 0.75:
            best = max(best, cover * (0.85 + 0.1 * min(1.0, len(qs) / len(cs))))
        else:
            best = max(best, cover * 0.75)
    # The whole-text similarity, unless even its upper bounds cannot beat the word score.
    bar = max(best, floor - 1e-4) if best < floor else best   # 1e-4: the score is rounded to 4 places
    sm = SequenceMatcher(None, q_norm, c_norm)
    if sm.real_quick_ratio() * 0.9 > bar and sm.quick_ratio() * 0.9 > bar:
        best = max(best, sm.ratio() * 0.9)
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

    def name_hints(self, max_chars: int = 700, first: Iterable[str] = ()) -> str:
        """Client and company names for Whisper's prompt, so unusual names ("Fabrikam",
        "Granite Peak") are heard correctly. Whisper reads at most ~220 tokens of prompt, so the
        list is capped. `first` (option ids: say, the clients of the latest saved activities)
        come first. Then each list in turn (clients, companies, deals) if all of it still fits:
        of a list of thousands, the few dozen names that fit would be picked by the alphabet and
        would only pull what is heard towards them."""
        out, seen = "Names: ", set()

        def short(o: CatalogOption) -> str:
            return o.label.split(" - ")[0].strip()

        def fits(names: list[str]) -> bool:
            return len(out) + sum(len(n) + 2 for n in names) <= max_chars

        def add(names: list[str]) -> None:
            nonlocal out
            for n in names:
                if n and n.lower() not in seen and fits([n]):
                    seen.add(n.lower())
                    out += n + ", "

        add([short(o) for o in (self._by_id.get(i) for i in first) if o is not None])
        for kind in ("clients", "companies", "deals"):
            names = [n for n in dict.fromkeys(short(o) for o in sorted(self._by_kind.get(kind, []), key=lambda o: o.label))
                     if n and n.lower() not in seen]
            if names and fits(names):
                add(names)
        return out.rstrip(", ") + "." if seen else ""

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
                s = max(score_text(query, m, MIN_SCORE) for m in o.match_strings())
                # Words from the description ("CFO, XYZ Finance") help tell same-named
                # options apart, but alone they never make a confident match: saying only
                # "XYZ Finance" must not silently select Michael Brown. Ask instead.
                if s >= STRONG and not _names_said(query, o, person=kind == "clients"):
                    s = STRONG - 0.01
            if s >= MIN_SCORE:
                scored.append(Scored(o, s))
        scored.sort(key=lambda x: (-x.score, x.option.label))
        return scored[:limit]

    def options(self, kind: str) -> list[CatalogOption]:
        return list(self._by_kind.get(kind, []))

    def type_ahead(self, kind: str, query: str, limit: int = 20) -> list[CatalogOption]:
        """The search box on the screen: options while the user types ("mich" finds Michael
        Brown, "con" finds Contoso). Unlike search(), which the voice assistant uses to resolve
        a spoken name and where a part of a word must never select anything, a partial word
        matches here: this only lists options, and the person picks one."""
        options = self._by_kind.get(kind, [])
        q = normalize(query)
        if not q:
            return sorted(options, key=lambda o: o.label.lower())[:limit]
        q_toks = q.split()
        scored: list[tuple[float, CatalogOption]] = []
        for o in options:
            names = [normalize(o.label), *(normalize(a) for a in o.aliases)]
            name_words = [w for n in names for w in n.split()]
            desc_words = normalize(o.sublabel or "").split()
            if q in names:
                s = 1.0                                   # the whole name
            elif any(n.startswith(q) for n in names):
                s = 0.95                                  # the start of the name
            elif all(any(w.startswith(t) for w in name_words) for t in q_toks):
                s = 0.9                                   # the start of each word typed ("sar ch")
            elif len(q) >= 3 and any(q in n for n in names):
                s = 0.8                                   # inside the name
            elif all(any(w.startswith(t) for w in name_words + desc_words) for t in q_toks):
                s = 0.7                                   # with the description ("rahul mumbai")
            elif len(q) >= 4:
                s = max(score_text(query, m) for m in o.match_strings()) * 0.85   # a typo
                if s < MIN_SCORE:
                    continue
            else:
                continue
            scored.append((s, o))
        scored.sort(key=lambda x: (-x[0], x[1].label.lower()))
        return [o for _, o in scored[:limit]]

    def resolve(self, kind: str, query: str) -> Resolution:
        scored = self.search(kind, query)
        return resolve_scored(scored)


def _names_said(query: str, o, person: bool = False) -> bool:  # noqa: ANN001
    """True if the query contains the option's own name (label or an alias), fuzzily. For a
    client (a person), the middle name need not be said: "Vikram Mehta" is "Vikram K Mehta" or
    "Vikram Kumar Mehta". The first and last words always must ("M&M Finance" needs its "M")."""
    said = core_tokens(query)
    for name in [o.label, *o.aliases]:
        toks = core_tokens(name)
        if person and len(toks) >= 3:
            inner = [t for t in toks[1:-1] if len(t) > 1]          # middle initials left out
            toks = [toks[0], *inner, toks[-1]]
            if len(toks) == 3:
                toks = [toks[0], toks[2]]                         # one middle name left out
        if toks and all(any(t == w or SequenceMatcher(None, t, w).ratio() >= 0.8 for w in said) for t in toks):
            return True
    return False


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


def resolve_named(catalog: Catalog, kind: str, name: str, qualifier: str | None = None) -> Resolution:
    """Resolve a name, using the user's qualifier ("from ABC Technologies", "in Mumbai")
    to pick between same-named options. The name itself must still match strongly."""
    base = catalog.resolve(kind, name)
    if not qualifier or base.status == "not_found":
        return base
    if base.status == "matched":
        return base
    combined = catalog.resolve(kind, f"{name} {qualifier}")
    if combined.status == "matched" and combined.option and score_text(name, combined.option.label) >= STRONG:
        return combined
    picked = pick_by_words(qualifier, [c.option for c in base.candidates])
    if picked is not None:
        return Resolution("matched", picked, base.candidates)  # type: ignore[arg-type]
    return base


_ORDINALS = {
    "first": 0, "1st": 0, "one": 0, "second": 1, "2nd": 1, "two": 1, "third": 2, "3rd": 2,
    "three": 2, "fourth": 3, "4th": 3, "four": 3, "fifth": 4, "5th": 4, "five": 4,
}


def _option_tokens(o) -> set[str]:  # noqa: ANN001 - CatalogOption or Option
    return set(core_tokens(f"{o.label} {o.sublabel or ''}"))


def pick_by_words(answer: str, options: list) -> object | None:  # noqa: ANN001
    """The single option whose distinguishing words appear in the answer, else None.
    Words shared by every option (e.g. the common name) do not count."""
    if not options:
        return None
    sets = [_option_tokens(o) for o in options]
    common = set.intersection(*sets) if sets else set()
    said = set(core_tokens(answer))
    scored = []
    for o, toks in zip(options, sets):
        distinct = toks - common
        hits = {t for t in said if any(t == d or (len(t) > 3 and SequenceMatcher(None, t, d).ratio() >= 0.85) for d in distinct)}
        scored.append((len(hits), o))
    best = max(s for s, _ in scored)
    winners = [o for s, o in scored if s == best]
    return winners[0] if best > 0 and len(winners) == 1 else None


def pick_candidate(answer: str, options: list) -> object | None:  # noqa: ANN001
    """Resolve a clarification answer: an ordinal ("the second one") or distinguishing words
    ("the one from Mumbai"). Returns None unless exactly one option is meant."""
    toks = normalize(answer).split()
    ords = {_ORDINALS[t] for t in toks if t in _ORDINALS and t not in ("one",)}
    if "last" in toks:
        ords.add(len(options) - 1)
    if len(ords) == 1:
        i = ords.pop()
        if 0 <= i < len(options):
            return options[i]
    return pick_by_words(answer, options)


_COMMON = {"report", "update", "review", "weekly", "monthly", "research", "strategy", "outlook", "sector", "group"}


def scan_mentions(catalog: Catalog, kind: str, text: str) -> list[CatalogOption]:
    """Options whose full name or alias the user said word-for-word (rule-based, no LLM).
    Single-word names count only if distinctive (5+ letters, not a common word)."""
    said = core_tokens(text)
    found: list[tuple[int, CatalogOption]] = []
    for o in catalog._by_kind.get(kind, []):  # noqa: SLF001
        for phrase in [o.label, *o.aliases]:
            toks = core_tokens(phrase)
            if not toks or (len(toks) == 1 and (len(toks[0]) < 5 or toks[0] in _COMMON)):
                continue
            n = len(toks)
            if any(said[i:i + n] == toks for i in range(len(said) - n + 1)):
                found.append((n, o))
                break
    found.sort(key=lambda x: -x[0])
    out: list[CatalogOption] = []
    for _, o in found:
        if o not in out:
            out.append(o)
    return out
