"""Checks every statement of a meeting summary against the transcript, in code.

The language model writes the summary; this module decides what may be shown. For each
statement it finds the transcript lines that support it (the best-matching run of a few
consecutive lines), keeps those line numbers as its evidence, and applies the rules:

- Most of a statement's content words must appear in its supporting lines.
- Every number in a statement must appear in or next to those lines.
- Every name must have been said in the meeting.
- A decision needs agreement words in its lines ("agreed", "let's go with", "that's decided");
  without them it is only a proposal and is shown as one.
- An action item needs a request or commitment in its lines ("can you", "I will", "please").
  Its owner must be named where the task is given, and its deadline must have been said;
  otherwise they become "not specified". Who spoke is never used: transcripts have no speakers.
- A question needs a question or an open point in its lines.

What fails is removed (or downgraded) and listed in the report, so nothing unsupported is
shown and nothing is removed silently. This costs no model call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

# ------------------------------------------------------------------ tokens
_TOKEN = re.compile(r"[A-Za-z]*\d+(?:[.,]\d+)*[A-Za-z]*|[A-Za-z]+(?:'[A-Za-z]+)?")
_ORDINAL_DIGITS = re.compile(r"^(\d+)(st|nd|rd|th)$")
_SCALED = re.compile(r"^(\d+(?:\.\d+)?)([kmb])n?$")
_SCALE_WORDS = {"k": "thousand", "m": "million", "b": "billion"}

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_ORDINALS = {w: i + 4 for i, w in enumerate(
    "fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
    "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth".split())}
_TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_TENS_ORD = {w: (i + 2) * 10 for i, w in enumerate(
    "twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth".split())}

STOP = set("""
a about above after again against all also am an and any are aren't as at be because been before being
below between both but by can can't could couldn't did didn't do does doesn't doing don't down during each
few for from further get gets got had hadn't has hasn't have haven't having he he'd he'll he's her here
hers herself him himself his how i i'd i'll i'm i've if in into is isn't it it's its itself just let let's
me more most mustn't my myself no nor not now of off on once only or other ought our ours ourselves out
over own same shan't she she'd she'll she's should shouldn't so some such than that that's the their
theirs them themselves then there there's these they they'd they'll they're they've this those through to
too under until up very was wasn't we we'd we'll we're we've were weren't what what's when where which
while who whom why will with won't would wouldn't you you'd you'll you're you've your yours yourself
yourselves okay ok yes yeah right well really actually basically like going gonna want wanted think
thought know mean say said says thing things lot bit maybe also still already just
meeting meetings team discuss discussed discussion discussions participant participants speaker speakers
mention mentioned mentions note noted notes talk talked talking point points topic topics item items
regarding regard overall agreed agree decided decide decision decisions propose proposed proposal
suggest suggested suggestion action task tasks need needs needed raised raise update updated
""".split())

_STEM_SUFFIXES = ("ations", "ation", "ings", "ing", "ies", "ied", "ed", "es", "ly", "s")


def _stem(w: str) -> str:
    if w.isdigit() or any(c.isdigit() for c in w):
        return w
    for suf in _STEM_SUFFIXES:
        if len(w) > len(suf) + 2 and w.endswith(suf):
            w = w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
            break
    return w.rstrip("e") or w


def words(text: str) -> list[str]:
    """Lower-case tokens with numbers normalised: 'twenty five' / '25th' / 'twenty-fifth' -> '25',
    '2.4M' -> '2.4' 'million', '1,500' -> '1500'."""
    out: list[str] = []
    for raw in _TOKEN.findall(text.replace("-", " ")):
        t = raw.lower().replace(",", "")
        if m := _ORDINAL_DIGITS.match(t):
            t = m.group(1)
        if m := _SCALED.match(t):
            out += [m.group(1), _SCALE_WORDS[m.group(2)]]
            continue
        if t in _UNITS or t in _ORDINALS:
            n = _UNITS.get(t, _ORDINALS.get(t))
            if out and out[-1].isdigit() and int(out[-1]) in _TENS.values() and n is not None and 0 < n < 10:
                out[-1] = str(int(out[-1]) + n)   # twenty five / twenty-fifth
                continue
            out.append(str(n))
        elif t in _TENS or t in _TENS_ORD:
            out.append(str(_TENS.get(t, _TENS_ORD.get(t))))
        elif t == "percent" or t == "per":
            out.append(t)
        else:
            out.append(t)
    return out


def content(text: str) -> set[str]:
    # "1" is mostly the word "one" ("the second one"): it would match almost any line.
    return {_stem(w) for w in words(text)
            if (re.match(r"^\d", w) and w != "1" or len(w) > 2) and w not in STOP}


_AGREEMENT_WORDS = content("agree agreed agreement decide decided decision confirm confirmed approve approved settled")


def numbers(text: str) -> set[str]:
    return {w for w in words(text) if re.match(r"^\d+(\.\d+)?$", w)}


_SENTENCE_START = re.compile(r"(^|[.!?:;]\s+|\(\s*|\"\s*)$")
_NOT_NAMES = {"i", "i'm", "i'll", "i've", "i'd", "ok", "okay", "the", "a", "an"}


def names(text: str) -> set[str]:
    """Capitalised words that are not at the start of a sentence: names, products, places."""
    found: set[str] = set()
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9']*", text):
        w = m.group(0)
        if not w[0].isupper() or w.lower() in _NOT_NAMES:
            continue
        if _SENTENCE_START.search(text[: m.start()]):
            continue
        found.add(_stem(w.lower()))
    return found


def similar(a: str, b: str) -> float:
    ca, cb = content(a), content(b)
    if not ca or not cb:
        return SequenceMatcher(None, a.lower(), b.lower()).ratio()
    return len(ca & cb) / min(len(ca), len(cb)) if min(len(ca), len(cb)) >= 3 else len(ca & cb) / max(len(ca), len(cb))


# -------------------------------------------------------------------- cues
_AGREE = re.compile(
    r"\b(agreed|we agree|all agree|everyone agrees|i agree|decided|decision is|we('ll| will) go with|"
    r"let'?s (go with|go ahead|do (it|that|this)|use|keep|switch|stick with|make|move(?! on)|launch|ship|plan|book|set)|"
    r"go ahead|approved?|confirmed|finali[sz]ed|settled|that'?s (decided|the plan|final|settled|agreed)|"
    r"plan is agreed|done deal|signed off|we('re| are) going (to|with)|sounds good|works for (everyone|us|me)|"
    r"we('ll| will) (do|move|use|keep|switch|launch|ship|start|stop|hire|cancel|postpone|delay))\b",
    re.IGNORECASE)
_NOT_DECIDED = re.compile(
    r"\b(not (yet )?(decided|agreed|settled|confirmed|final)|(haven'?t|hasn'?t|didn'?t) (yet )?(decided|agreed|settled|confirmed)|"
    r"no decision|undecided|leave (that|it|this) open|still open|to be decided|tbd|not sure|"
    r"let'?s (think|discuss|revisit|wait|check)|park (that|it|this)|need to (think|check|decide)|whether)\b",
    re.IGNORECASE)
_PROPOSAL = re.compile(
    r"\b(should|could|might|maybe|perhaps|propose|suggest|what if|how about|idea|option|consider|"
    r"thinking about|would be|wonder)\b", re.IGNORECASE)
_OBJECT_OF = re.compile(r"\b(ask|asking|tell|check with|email|call|contact|ping|talk to|speak to|speak with|"
                        r"send it to|send \w+ to|inform|remind|from|with)\s+(the\s+|our\s+)?$", re.IGNORECASE)
_NEED = re.compile(r"\b(need|needs|have|has) to\b|\blet'?s\b", re.IGNORECASE)
_REQUEST = re.compile(r"\b(can|could|would|will) you\b|\bplease\b|\bcan i ask you\b", re.IGNORECASE)
_COMMIT = re.compile(
    r"\b(i'?ll|i will|i'?m going to|i can (?!see|hear|imagine|tell|understand|think|say|only|also|just|not)\w+|we'?ll|we will|will do|on it|"
    r"i'?ll take|i can take|take care of|action item|assign(ed)?|responsible for|follow up|make sure|"
    r"(need|needs|has|have) to|let'?s (?!move on|see|start|begin|talk|think|wait|discuss|leave|keep|park|wrap|stop|end|meet)\w+|"
    r"let'?s (discuss|talk about) (that|it|this) with|"
    r"let'?s (leave|keep|park) (that|it|this) open,? and (?!see|wait|think)\w+)\b", re.IGNORECASE)
_FUTURE_COMMIT = re.compile(r"\b(i'?ll|i will|i'?m going to|i can (?!see|hear|imagine|tell|understand|think|say|only|also|just|not)\w+|will do|on it|"
                            r"we'?ll|we will)\b", re.IGNORECASE)
_HYPOTHETICAL = re.compile(r"\b(if we|if i|maybe|might|would be nice|what if|could we|in case)\b", re.IGNORECASE)
_ACCEPT = re.compile(r"\b(yes|yeah|sure|okay|ok|will do|i'?ll|i will|on it|no problem|got it|can do|of course|absolutely)\b",
                     re.IGNORECASE)
# Words that leave something unresolved. Not bare "open" ("open the SRE role") or "ask".
_OPEN = re.compile(
    r"\?|\b(not sure|unclear|don'?t know|do not know|need to (check|find out|confirm|decide|ask)|find out|tbd|"
    r"(leave|left|keep|still|remains?|stays?) (that |it |this )?open|open (question|issue|point)|"
    r"pending|depends|decide later|whether|haven'?t (decided|settled|agreed)|not (decided|settled|agreed)|"
    r"waiting|unknown|unresolved|revisit|follow up)\b", re.IGNORECASE)


_CLAIMS_DECISION = re.compile(r"\b(agreed|decided|decision|confirmed|finali[sz]ed|approved|settled on)\b", re.IGNORECASE)


def raises_question(text: str) -> bool:
    """A line that leaves something open. A request ("Vikram, can you …?") ends in "?" too,
    but it asks for work, not for an answer."""
    m = [x.group(0) for x in _OPEN.finditer(text)]
    if not m:
        return False
    return not (set(m) == {"?"} and _REQUEST.search(text))
_TIME_WORDS = set("""
today tonight tomorrow yesterday morning afternoon evening noon midnight week weeks weekend month months
quarter year eod eow eom asap end next this monday tuesday wednesday thursday friday saturday sunday
january february march april may june july august september october november december jan feb mar apr
jun jul aug sep sept oct nov dec q1 q2 q3 q4 hour hours day days sprint
""".split())
_GENERIC_OWNERS = {"we", "us", "you", "i", "me", "they", "them", "someone", "somebody", "anyone", "everyone",
                   "team", "the team", "all", "everybody", "speaker", "participant", "participants", "unknown",
                   "none", "not specified", "n/a", "tbd", "he", "she", "group"}


# --------------------------------------------------------------- evidence
@dataclass
class Line:
    idx: int          # the segment's index in the meeting
    text: str
    toks: set[str]
    nums: set[str]


@dataclass
class Finding:
    ok: bool
    lines: list[int]
    reason: str = ""


@dataclass
class Report:
    kept: int = 0
    removed: list[dict] = field(default_factory=list)
    changed: list[dict] = field(default_factory=list)

    def drop(self, section: str, text: str, reason: str) -> None:
        self.removed.append({"section": section, "text": text[:300], "reason": reason})

    def change(self, section: str, text: str, what: str) -> None:
        self.changed.append({"section": section, "text": text[:300], "change": what})

    def as_dict(self) -> dict:
        return {"kept": self.kept, "removed": self.removed[:60], "changed": self.changed[:60]}


WINDOW = 5      # a statement may draw on up to 5 consecutive lines (a question, its answer, agreement)
NEARBY = 3      # numbers must appear within this many lines of its evidence


class Transcript:
    def __init__(self, segments: list[dict]):
        self.lines = [Line(int(s.get("idx", i)), s["text"], content(s["text"]), numbers(s["text"]))
                      for i, s in enumerate(segments) if str(s.get("text", "")).strip()]
        self.all_toks: set[str] = set().union(*(ln.toks for ln in self.lines)) if self.lines else set()
        self.all_names = {_stem(w) for ln in self.lines for w in words(ln.text)}
        self.pos = {ln.idx: i for i, ln in enumerate(self.lines)}

    # The best-supporting window of consecutive lines for a statement.
    def support(self, text: str) -> tuple[float, int, int, set[str]]:
        want = content(text)
        if not want or not self.lines:
            return 0.0, 0, 0, set()
        best = (0.0, 0, 0, set())
        n = len(self.lines)
        hits = [want & ln.toks for ln in self.lines]
        for i in range(n):
            if not hits[i]:
                continue
            got: set[str] = set()
            for j in range(i, min(n, i + WINDOW)):
                got |= hits[j]
                cov = len(got) / len(want)
                # Best coverage; between equal ones the shortest run of lines.
                if cov > best[0] + 1e-9 or (abs(cov - best[0]) <= 1e-9 and j - i < best[2] - best[1]):
                    best = (cov, i, j, set(got))
        return best

    def evidence(self, i: int, j: int, want: set[str]) -> list[int]:
        """The lines that carry the statement: two or more of its words, or the best line."""
        hits = [(len(want & self.lines[k].toks), k) for k in range(i, j + 1)]
        top = max(h for h, _ in hits)
        return [self.lines[k].idx for h, k in hits if h >= min(2, top)]

    def span(self, i: int, j: int, pad: int) -> list[Line]:
        return self.lines[max(0, i - pad): min(len(self.lines), j + pad + 1)]


def _plain(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


class Verifier:
    def __init__(self, segments: list[dict]):
        self.t = Transcript(segments)
        self.report = Report()

    # ------------------------------------------------------------ general
    def check(self, text: str, min_cover: float = 0.5) -> Finding:
        text = _plain(text)
        want = content(text)
        if not want:
            return Finding(False, [], "says nothing specific")
        cov, i, j, got = self.t.support(text)
        need = min_cover if len(want) > 2 else 1.0
        if cov < need:
            return Finding(False, [], "not supported by the transcript")
        lines = self.t.evidence(i, j, got)
        near = self.t.span(i, j, NEARBY)
        said_nums = set().union(*(ln.nums for ln in near))
        if missing := sorted(numbers(text) - said_nums):
            return Finding(False, lines, f"the number {missing[0]} was not said here")
        if missing := sorted(names(text) - self.t.all_names):
            return Finding(False, lines, f"'{missing[0]}' was never mentioned")
        return Finding(True, lines)

    def _window(self, lines: list[int], pad: int = 1) -> list[Line]:
        pos = [self.t.pos[x] for x in lines if x in self.t.pos]
        if not pos:
            return []
        return self.t.span(min(pos), max(pos), pad)

    # ----------------------------------------------------------- sections
    def statements(self, section: str, items: list[str], min_cover: float = 0.5,
                   cue=None, cue_reason: str = "") -> list[dict]:
        """cue: a test one of the supporting lines themselves must pass (not their neighbours)."""
        out = []
        for raw in items:
            text = _plain(raw)
            if not text:
                continue
            f = self.check(text, min_cover)
            if not f.ok:
                self.report.drop(section, text, f.reason)
                continue
            if cue is not None and not any(cue(ln.text) for ln in self._window(f.lines, 0)):
                self.report.drop(section, text, cue_reason)
                continue
            if section in ("topics", "notes") and _CLAIMS_DECISION.search(text) and self._agreed(text, f.lines) is None:
                self.report.drop(section, text, "it says this was agreed, but no agreement was recorded")
                continue
            out.append({"text": text, "lines": f.lines})
            self.report.kept += 1
        return out

    def decisions(self, items: list[str]) -> tuple[list[dict], list[dict]]:
        """Returns (confirmed decisions, items downgraded to proposals)."""
        confirmed, downgraded = [], []
        for raw in items:
            text = _plain(raw)
            if not text:
                continue
            f = self.check(text)
            if not f.ok:
                self.report.drop("decisions", text, f.reason)
                continue
            if (at := self._agreed(text, f.lines)) is not None:
                confirmed.append({"text": text, "lines": sorted({*f.lines, at})})
                self.report.kept += 1
            else:
                downgraded.append({"text": text, "lines": f.lines})
                self.report.change("decisions", text, "no agreement was recorded, so it is listed as a proposal")
        return confirmed, downgraded

    def _agreed(self, text: str, lines: list[int]) -> int | None:
        """Agreement next to the evidence that is about the same thing: it repeats the
        decision's words ("I agree, let's move the release to January 17"), or it is a short
        reply right after an evidence line ("Agreed.", "Yes, let's do that"). Agreement about
        something else nearby does not count. The word "agreed" itself does not count as shared."""
        want = content(text) - _AGREEMENT_WORDS
        ev = set(lines)
        near = self._window(lines, 1)
        for k, ln in enumerate(near):
            if not _AGREE.search(ln.text) or _NOT_DECIDED.search(ln.text):
                continue
            if len(want & ln.toks) >= min(2, len(want)):
                return ln.idx
            if k and near[k - 1].idx in ev and len(ln.text.split()) <= 12:
                return ln.idx
        # The best-matching evidence can be another mention of the same thing ("let's look at
        # the hiring plan"); an agreement that repeats the decision's words counts wherever it is.
        if len(want) >= 2:
            need = max(2, -(-len(want) * 3 // 5))  # most of its words, not just two of them
            for ln in self.t.lines:
                if _AGREE.search(ln.text) and not _NOT_DECIDED.search(ln.text) and len(want & ln.toks) >= need:
                    return ln.idx
        return None

    def put_forward(self, items: list[dict]) -> list[dict]:
        """Proposals: someone has to have put it forward ("maybe we should…", "we need to…").
        Stops a stated fact or an invented plan ("QA will fix the second bug") being listed
        as a proposal."""
        out = []
        for it in items:
            if any(_PROPOSAL.search(ln.text) or _NEED.search(ln.text) for ln in self._window(it["lines"], 0)):
                out.append(it)
            else:
                self.report.drop("proposals", it["text"], "nobody proposed it")
        return out

    def action_items(self, items: list[dict]) -> list[dict]:
        out = []
        for a in items:
            if not isinstance(a, dict):
                continue
            task = _plain(a.get("task"))
            if not task:
                continue
            f = self.check(task, 0.5)
            if not f.ok:
                self.report.drop("action_items", task, f.reason)
                continue
            near = self._window(f.lines, 1)
            want = content(task)
            cue_lines = []
            for k, ln in enumerate(near):
                asked, committed = _REQUEST.search(ln.text), _COMMIT.search(ln.text)
                if not (asked or committed) or (_HYPOTHETICAL.search(ln.text) and not asked):
                    continue
                reply = near[k + 1] if k + 1 < len(near) else None
                if want & ln.toks:
                    cue_lines.append(ln)       # "Vikram, can you prepare the design…" / "I will send the report"
                elif asked and reply is not None and len(want & reply.toks) >= 2 and _FUTURE_COMMIT.search(reply.text):
                    cue_lines += [ln, reply]   # "Anita, could you take that?" "Yes, I will do the screenshots."
            if not cue_lines:
                self.report.drop("action_items", task, "nobody was asked to do it or agreed to do it")
                continue
            owner = self._owner(task, _plain(a.get("owner")), near, cue_lines)
            deadline = self._deadline(task, _plain(a.get("deadline") or a.get("due")), cue_lines + self._window(f.lines, 0))
            status = self._status(cue_lines, near)
            ev = sorted({*f.lines, *(ln.idx for ln in cue_lines)})
            out.append({"task": task, "owner": owner, "deadline": deadline, "status": status, "lines": ev})
            self.report.kept += 1
        return out

    def _owner(self, task: str, owner: str, near: list[Line], cue_lines: list[Line]) -> str | None:
        if not owner:
            return None
        if owner.lower() in _GENERIC_OWNERS or len(owner) > 60:
            self.report.change("action_items", task, f"owner '{owner}' is not a named person, so it is not specified")
            return None
        want = {_stem(w) for w in words(owner)} - {_stem(w) for w in STOP}
        if not want:
            return None
        # Named where the task is given: in a request/commitment line, or in the line just before
        # a reply that commits ("Vikram, can you…?" "Sure, I will.").
        ok_lines = list(cue_lines)
        said = set().union(*({_stem(w) for w in words(ln.text)} for ln in ok_lines)) if ok_lines else set()
        if not want <= said:
            self.report.change("action_items", task, f"owner '{owner}' was not named for this task, so it is not specified")
            return None
        # "ask the sales team for data": the sales team is who is asked, not who does it.
        first = re.escape(owner.split()[0])
        spots = [ln.text[:m.start()] for ln in ok_lines for m in re.finditer(rf"\b{first}\b", ln.text, re.IGNORECASE)]
        if spots and all(_OBJECT_OF.search(before) for before in spots):
            self.report.change("action_items", task, f"'{owner}' is who the task involves, not who does it, so the owner is not specified")
            return None
        return owner

    def _deadline(self, task: str, due: str, near: list[Line]) -> str | None:
        if not due:
            return None
        toks = [w for w in words(due) if w not in STOP or w in _TIME_WORDS]
        has_time = any(w in _TIME_WORDS or w.isdigit() for w in toks)
        said = set().union(*({w for w in words(ln.text)} for ln in near)) if near else set()
        if has_time and all(w in said for w in toks):
            return due
        self.report.change("action_items", task, f"deadline '{due}' was not said for this task, so it is not specified")
        return None

    @staticmethod
    def _status(cue_lines: list[Line], near: list[Line]) -> str:
        """Agreed: someone said they would do it. Requested: a person was asked; no answer was
        recorded. Open: a need was stated ("someone needs to check the contract"); nobody took it on."""
        for ln in cue_lines:
            if not _REQUEST.search(ln.text) and (_FUTURE_COMMIT.search(ln.text) or re.search(r"\blet'?s\b", ln.text, re.I)):
                return "Agreed"
            if _REQUEST.search(ln.text):
                after = [x for x in near if x.idx > ln.idx][:1]
                if after and re.match(r"\s*(yes|yeah|sure|okay|ok|will do|i'?ll|i will|on it|no problem|got it|can do|"
                                      r"of course|absolutely)\b", after[0].text, re.I):
                    return "Agreed"
        return "Requested" if any(_REQUEST.search(ln.text) for ln in cue_lines) else "Open"

    def free_text(self, section: str, text: str, label: bool = False) -> str:
        """Overview and outcome: abstract by nature, so only names and numbers are checked,
        against the whole meeting. Labels (titles, written in Title Case) only for numbers."""
        text = _plain(text)
        if not text:
            return ""
        all_nums = set().union(*(ln.nums for ln in self.t.lines)) if self.t.lines else set()
        if missing := sorted(numbers(text) - all_nums):
            self.report.drop(section, text, f"the number {missing[0]} was not said")
            return ""
        if not label and (missing := sorted(names(text) - self.t.all_names)):
            self.report.drop(section, text, f"'{missing[0]}' was never mentioned")
            return ""
        return text


# ---------------------------------------------------- tasks found by rules
_REQUEST_SENTENCE = re.compile(
    r"^(?:(?:so|and|also|okay|ok|right|then|now)[, ]+)*(?P<name>[A-Z][a-z]+)(?:,)? (?:can|could|would|will) you "
    r"(?:please )?(?P<task>[^?.!]{6,})", re.UNICODE)
_DUE_TAIL = re.compile(
    r"\s+(?P<due>(?:by|before|until|no later than|next|this|end of|tomorrow|today|tonight)\b.*|on (?:monday|tuesday|wednesday|"
    r"thursday|friday|saturday|sunday|the \d|\d|january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\b.*)$", re.IGNORECASE)
_VAGUE_TASK = re.compile(r"^(take|do|handle|look into|check|own|try) (that|this|it|those|them)\b", re.IGNORECASE)
_NOT_A_NAME = {"Can", "Could", "Would", "Will", "So", "And", "Also", "Okay", "Ok", "Right", "Then", "Now", "Please",
               "Maybe", "Yes", "Yeah", "Sure", "Well", "Guys", "Everyone", "Team", "Someone", "Anyone", "Somebody",
               "Folks", "Hey", "Hi", "But", "Or", "If", "When", "What", "Who", "Why", "How", "The", "This", "That"}


def requested_tasks(segments: list[dict], vague: bool = False) -> list[dict]:
    """'Vikram, can you prepare the pricing page design by Friday?' -> a task with owner and
    deadline, in the speaker's own words. A safety net for tasks the model misses.
    vague=True also returns requests too vague to stand alone ("Anita, could you take that?"),
    marked "vague": they can name the owner of a task the model wrote from the same lines."""
    out = []
    lines = [s for s in segments if str(s.get("text", "")).strip()]
    for k, s in enumerate(lines):
        for sentence in re.split(r"(?<=[.!?])\s+", s["text"]):
            m = _REQUEST_SENTENCE.match(sentence.strip())
            if not m or m.group("name") in _NOT_A_NAME:
                continue
            task = m.group("task").strip().rstrip(",")
            due = None
            if d := _DUE_TAIL.search(task):
                due, task = d.group("due").strip(), task[: d.start()].strip()
            is_vague = len(task.split()) < 2 or bool(_VAGUE_TASK.match(task))
            if is_vague and not vague:
                continue
            nxt = lines[k + 1]["text"] if k + 1 < len(lines) else ""
            agreed = bool(_FUTURE_COMMIT.search(nxt))
            if not (due or agreed):
                continue  # answered on the spot ("can you give us an update?"), not a task
            out.append({"task": task[:1].upper() + task[1:], "owner": m.group("name"), "deadline": due,
                        **({"vague": True} if is_vague else {}),
                        "status": "Agreed" if agreed else "Requested",
                        "lines": [int(s.get("idx", k))] + ([int(lines[k + 1].get("idx", k + 1))] if agreed else [])})
    return out
