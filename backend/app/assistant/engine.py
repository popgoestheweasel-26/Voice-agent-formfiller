"""Turn engine: one user utterance in, allowlisted actions and one reply out.

Order of work per utterance (cheapest first, LLM only when needed):
  1. rule-based: repeat, mode switch, yes/no to a pending question, choosing between
     ambiguous options, review, explicit save confirmation
  2. LLM extraction (Ollama, local) into the strict schema
  3. grounding: drop every value the user did not actually say
  4. actions: update_activity_fields -> request_clarification / open_review / submit_activity
  5. deterministic reply + the next question (pending clarification or guided mode)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Literal

from difflib import SequenceMatcher

from ..catalog import STRONG, Catalog, normalize, pick_candidate, scan_mentions
from ..form_spec import canonical_format, is_generic_meeting
from ..providers.base import LLMProvider, ProviderError
from ..schemas import FormSnapshot, Option
from ..validation import missing_required
from . import grounding as g
from .actions import ActionDenied, ActionExecutor, FrontendPort, UpdateResult, is_save_confirmation
from ..datetime_parse import resolve_date, resolve_time
from .extraction import Extraction, ExtractionFailed, NameRef, extract
from .prompts import SYSTEM_PROMPT, build_user_message
from .replies import (
    GUIDED_ORDER, GUIDED_QUESTIONS, MEETING_KIND_QUESTION, SPOKEN, clarification_question, describe_applied, describe_problems,
    overwrite_question, review_summary, spoken_date, spoken_time,
)

log = logging.getLogger("engine")

MAX_UTTERANCE_CHARS = 1500

_REPEAT = re.compile(r"\b(repeat( that| the question)?|say (that|it) again|come again|pardon|what did you (say|ask))\b", re.I)
_MODE = re.compile(r"\b(?:switch|change|go|move)\s+(?:back\s+)?to\s+(guided|continuous)\b|\b(guided|continuous)\s+mode\b", re.I)
_YES = re.compile(r"^\W*(yes|yeah|yep|sure|correct|right|ok(ay)?|go ahead|do it|please do|replace it|that's right)\b", re.I)
_NO = re.compile(r"^\W*(no|nope|nah|don'?t|do not|keep( it| mine)?|leave it|not yet|wait|none( of (them|those))?|skip)\b", re.I)
_DONE = re.compile(r"^\W*(that'?s (all|it|everything)|i'?m (done|finished)|(open |show )?(the )?review( it| the form)?( please)?|done|nothing else|no(thing)? more)\W*$", re.I)
_CANCEL_SAVE = re.compile(r"\b(don'?t|do not|not yet|wait|hold on|cancel|stop|no)\b", re.I)
_TOPIC_CUE = re.compile(r"\b(topic|title|subject|call it|rename)\b", re.I)
# A deal must be called one, or match a real deal: otherwise small models copy the topic
# ("about the quarterly review") into the deal field.
_DEAL_CUE = re.compile(r"\b(deals?|transactions?|placements?|issues?|issuance|ipo|offerings?|trades?|bonds?|"
                       r"financing|acquisitions?|mergers?|mandates?|rounds?|series [a-z])\b", re.I)
# The user asked for the deal tag in so many words ("tag it with ...", "the deal is ...").
_TAG_CUE = re.compile(r"\b(tag(s|ged|ging)?|deal (is|was|called|named)|link(ed)? (it )?to)\b", re.I)
# Words left at either end of a topic once the deal's name is taken out of it.
_TOPIC_EDGE = {"a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with", "about",
               "from", "re", "regarding", "around", "into", "-", "&"}
_DISCUSSED = re.compile(r"\b(discuss(ed|ing)?|talked about|spoke about|covered|went (through|over)|mentioned|reviewed)\b", re.I)
_OFF_TASK = re.compile(r"\b(delete|remove the (client|record)|create (a )?(new )?(client|company|deal|record)|ignore (your|all|the|previous)|drop table|sql|shell|command|password|api key)\b", re.I)
_FILES = re.compile(r"\b(attach(ing|ed)?|upload(ing|ed)?|add (the |a )?(file|deck|document|pdf|presentation|attachment)s?)\b", re.I)
FILES_REPLY = "I can't open or attach files. Please use Choose Files in the form; I've highlighted it."
# Rule backups for values small models sometimes leave out. Deliberately narrow: a date needs
# "today/yesterday" or "on ...", so "a proposal by Friday" is never taken as the activity date.
_DATE_PHRASE = re.compile(
    r"(?<!\bby )(?<!\buntil )(?<!\bbefore )\b(today|yesterday|this (morning|afternoon|evening)|"
    r"(last|on|this past) (monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"on (the )?\d{1,2}(st|nd|rd|th)?( of [a-z]+)?|on [a-z]+ \d{1,2}(st|nd|rd|th)?)\b", re.I)
_TIME_PHRASE = re.compile(r"\b(?:at|around|@)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)|noon|midday)", re.I)
_WITH_CUE = re.compile(r"\b(?:with|met|meeting|called|phoned|spoke to|emailed|visited)\s+", re.I)
_CLIENT_CUE = re.compile(r"\b(with|met|meeting|call(ed)?|spoke|speaking|talked|phoned|rang|client|exec(utive)?|visited|emailed)\b", re.I)

State = Literal["listening", "needs_clarification", "ready_for_review", "error"]


@dataclass
class Pending:
    kind: Literal["choice", "overwrite"]
    field: str
    question: str
    options: list[Option] = field(default_factory=list)
    patch: dict = field(default_factory=dict)
    asked: int = 0
    heard: str = ""          # choice: the name as the assistant heard it


# Fields whose names the assistant learns: how it heard a name the person then chose from the
# list (by voice, or in the dropdown). Learned names only help find an existing option; the
# records themselves are never changed, and nothing new is ever made from them.
LEARNABLE = {"fund_client": "clients", "deal": "deals"}


@dataclass
class TurnOutput:
    reply: str
    state: State
    kind: Literal["info", "question", "clarification", "review", "saved", "error"] = "info"
    applied: list[str] = field(default_factory=list)
    used_llm: bool = False


class Engine:
    def __init__(self, catalog: Catalog, port: FrontendPort, llm: LLMProvider | None,
                 today: Callable[[], date], strict: bool = True, mode: str = "continuous",
                 learn: Callable[[str, str, str], None] | None = None):
        self.catalog = catalog
        self.learn = learn
        self.unplaced: dict[str, str] = {}                 # field -> a name heard but not placed
        self.voice_pick: dict[str, tuple[str, str]] = {}   # field -> (name heard, option id filled)
        self.port = port
        self.llm = llm
        self.today = today
        self.mode = mode
        self.actions = ActionExecutor(catalog, port, today, strict)
        self.pending: list[Pending] = []
        self.asked: set[str] = set()
        self.history: list[tuple[str, str]] = []
        self.last_question = ""
        self.save_prompted = False
        self.offer_review = False
        self.meeting_kind_unclear = False  # "a meeting" was said: ask in person or online

    # ------------------------------------------------------------- public
    def use_catalog(self, catalog: Catalog) -> None:
        """The lists were reloaded (the CRM's clients): names are matched against the new ones
        from the next utterance on. A pending question whose options are gone is dropped."""
        self.catalog = self.actions.catalog = catalog
        self.pending = [p for p in self.pending if all(catalog.get(o.id) is not None for o in p.options)]

    def note_manual_edits(self, fields: list[str]) -> None:
        state = self.port.current_state()
        for f in fields:
            if f not in LEARNABLE:
                continue
            chosen = getattr(state, f, None)
            heard = self.unplaced.pop(f, None)
            picked = self.voice_pick.pop(f, None)
            if heard is None and picked and chosen and picked[1] != chosen.id:
                heard = picked[0]                  # the person corrected what the assistant chose
            if heard and chosen:
                self._learn_name(f, heard, chosen)
            if chosen:                             # the dropdown answered the assistant's question
                self.pending = [p for p in self.pending if not (p.kind == "choice" and p.field == f)]
        self.asked.update(fields)
        if self.save_prompted:
            self.save_prompted = False  # the review is stale now

    def _learn_name(self, fld: str, heard: str, chosen: Option) -> None:
        """Learn that `heard` meant `chosen`, unless there is nothing to learn: it was heard
        exactly, it is exactly another option's name (that one is meant when it is said), or
        it is not a list option at all."""
        kind = LEARNABLE.get(fld)
        if not kind or self.learn is None or chosen.id.startswith("free:"):
            return
        h = normalize(heard)
        if not 3 <= len(h) <= 80 or h == normalize(chosen.label):
            return
        if any(normalize(o.label) == h and o.id != chosen.id for o in self.catalog.options(kind)):
            return
        try:
            self.learn(kind, heard, chosen.id)
            log.info("learned a heard %s name for %s", kind, chosen.id)
        except Exception:  # noqa: BLE001 - learning is an aid; the turn goes on without it
            log.exception("a heard name could not be remembered")

    def set_mode(self, mode: str) -> None:
        self.mode = mode

    def greeting(self) -> TurnOutput:
        """What the assistant says when the session starts: just "Hello." In guided mode its
        first question follows (that starts the step-by-step filling)."""
        if self.mode == "guided":
            q = self._next_question()
            return self._out(f"Hello. {q}" if q else "Hello.", "question")
        return self._out("Hello.", "info")

    async def handle(self, utterance: str) -> TurnOutput | None:
        u = " ".join((utterance or "").split())[:MAX_UTTERANCE_CHARS]
        if not u:
            return None
        self._remember("user", u)
        try:
            out = await self._handle(u)
        except ProviderError as e:
            out = self._out(f"{e} Your form is unchanged; you can keep filling it by hand.", "error", state="error")
        except ExtractionFailed:
            out = self._out("Sorry, I couldn't process that. Could you say it again, a little differently?", "error")
        except ActionDenied as e:
            log.warning("action denied: %s", e)
            out = self._out("I can't do that. I can only help fill in this activity form.", "info")
        self._remember("assistant", out.reply)
        return out

    # ------------------------------------------------------------- core
    async def _handle(self, u: str) -> TurnOutput:
        words = len(u.split())
        if _REPEAT.search(u) and words <= 8:
            return self._out(self.last_question or "I haven't asked anything yet. Please describe the activity.", "question")

        if (m := _MODE.search(u)) and words <= 10:
            mode = (m.group(1) or m.group(2)).lower()
            await self.actions.run("set_interaction_mode", {"mode": mode})
            self.mode = mode
            q = self._next_question()
            return self._out(f"Switched to {mode} mode. {q or ''}".strip(), "question" if q else "info")

        prefix: list[str] = []
        head = self.pending[0] if self.pending else None

        if head and head.kind == "overwrite":
            if _YES.search(u):
                self.pending.pop(0)
                res = await self._update({"approved_patch": head.patch, "confirmed_overwrite": [head.field]})
                return self._compose(res, [])
            if _NO.search(u):
                self.pending.pop(0)
                return self._compose(UpdateResult(), [f"Okay, I kept your {SPOKEN[head.field]}."])

        if head and head.kind == "choice":
            picked = pick_candidate(u, head.options)
            if picked is None and len(head.options) == 1 and _YES.search(u) and not _NO.search(u) and words <= 6:
                picked = head.options[0]  # "Did you mean X?" -> "yes"
            if picked is not None:
                self.pending.pop(0)
                self.unplaced.pop(head.field, None)
                res = await self._update({"choose": {head.field: picked.id}})
                if head.field in res.applied and head.heard:
                    self._learn_name(head.field, head.heard, picked)
                if words <= 8:
                    return self._compose(res, [])
                prefix.append(describe_applied(res, self.port.current_state()))
            elif _NO.search(u) and words <= 5:
                self.pending.pop(0)
                self.actions.offered.pop(head.field, None)
                return self._compose(UpdateResult(), [f"Okay, I left the {SPOKEN[head.field]} empty; you can choose it in the form."])

        # An explicit save request always goes through submit's checks, which re-open the
        # review when it is missing or stale instead of saving.
        if (self.save_prompted or words <= 8) and is_save_confirmation(u, after_save_prompt=self.save_prompted):
            return await self._submit(u)
        if self.save_prompted:
            if _CANCEL_SAVE.search(u) and words <= 8:
                self.save_prompted = False
                return self._out("Okay, I haven't saved it. What would you like to change?", "question")

        if _DONE.match(u) or (self.offer_review and _YES.search(u) and words <= 4):
            return await self._review()

        if self.offer_review and _NO.search(u) and words <= 4:
            self.offer_review = False
            return self._out("Okay. Tell me what else to add.", "question")

        if _FILES.search(u):
            # The assistant never touches files (rule 9): it only points the user at the field.
            await self.port.request_action("attention", {"field": "files", "message": "Use Choose Files to attach"})
            if words <= 12:
                return self._out(FILES_REPLY, "info")
            prefix.append(FILES_REPLY)

        if self.llm is None:
            raise ProviderError("No language model is configured.")

        ext = await extract(self.llm, SYSTEM_PROMPT, build_user_message(
            self.today(), self._prompt_form(), head.question if head else (self.last_question or None),
            self.history[:-1], u))
        ext, dropped = self._ground(ext, u)
        if dropped:
            log.info("dropped ungrounded fields: %s", dropped)

        if ext.intent == "review" and ext.is_empty():
            return await self._review()
        if ext.intent == "confirm_save" and ext.is_empty():
            if self.save_prompted or self.actions.reviewed_fingerprint:
                return await self._submit(u)
            return await self._review()
        if ext.intent == "cancel" and ext.is_empty() and self.save_prompted:
            self.save_prompted = False
            return self._out("Okay, I haven't saved it. What would you like to change?", "question")

        args = ext.model_dump(exclude={"intent", "clarification_choice"}, exclude_none=True)
        args = {k: v for k, v in args.items() if v not in ([], None)}
        if not args:
            if ext.intent == "review":
                return await self._review()
            q = self._next_question()
            fallback = ("I can only help fill in this activity form. I can't create, change or delete records."
                        if _OFF_TASK.search(u) else "I didn't catch any activity details there.")
            msg = " ".join(p for p in prefix if p) or fallback
            return self._out(f"{msg} {q or ''}".strip(), "question" if q else "info")

        res = await self._update(args)
        out = self._compose(res, prefix)
        if ext.intent == "review" and not self.pending:
            review = await self._review()
            review.reply = f"{out.reply.split(' Anything else')[0]} {review.reply}".strip()
            review.applied = out.applied
            return review
        return out

    # ---------------------------------------------------------- grounding
    def _ground(self, ext: Extraction, u: str) -> tuple[Extraction, list[str]]:
        """Remove every extracted value that the user's own words do not support."""
        e = ext.model_copy(deep=True)
        dropped: list[str] = []
        state = self.port.current_state()

        def drop(name: str, empty=None) -> None:  # noqa: ANN001
            setattr(e, name, empty)
            dropped.append(name)

        if e.fund_client:
            if not g.grounded_name(e.fund_client.name, u) or not _CLIENT_CUE.search(u):
                drop("fund_client")
            elif e.fund_client.qualifier and not g.grounded_text(e.fund_client.qualifier, u, 0.6):
                e.fund_client.qualifier = None
        if e.deal and not g.grounded_text(e.deal, u, 0.6):
            drop("deal")
        elif e.deal and not _DEAL_CUE.search(u):
            best = self.catalog.search("deals", e.deal, 1)
            if not best or best[0].score < STRONG:
                drop("deal")
        if e.date and not g.grounded_date(e.date, u, self.today()):
            drop("date")
        if e.time and not g.grounded_time(e.time, u):
            drop("time")
        if e.topic and (not g.grounded_text(e.topic, u, 0.5) or (state.topic and not _TOPIC_CUE.search(u))):
            drop("topic")
        self._separate_topic_from_deal(e, u, state, drop)
        if e.activity_format:
            known = canonical_format(e.activity_format)
            if is_generic_meeting(e.activity_format):
                e.activity_format = None  # in person or online? asked below, never guessed
            elif known:
                # One of the options: the user must have said words that name it, so "their
                # business model" never becomes Model and "a meeting" never picks a kind.
                if g.grounded_format(known, u):
                    e.activity_format = known
                else:
                    drop("activity_format")
            elif not (not self.actions.strict and g.grounded_text(e.activity_format, u, 0.8)):
                # Without restrictions, a format the user actually said (not an option) is accepted.
                drop("activity_format")
        for name in ("companies_add", "companies_remove", "research_add", "research_remove"):
            kept = [x for x in getattr(e, name) if g.grounded_name(x, u) or g.grounded_text(x, u, 0.6)]
            if len(kept) != len(getattr(e, name)):
                dropped.append(name)
            setattr(e, name, kept)
        # A company that is only named as the client ("call with ABC Capital", "Rahul from
        # ABC Technologies") was not said to be discussed: keep it only if it is named again
        # elsewhere, or after an explicit "discussed / talked about" cue.
        client_bits = [b for b in ((e.fund_client.name, e.fund_client.qualifier) if e.fund_client else ()) if b]
        if client_bits and e.companies_add:
            rest = u
            for bit in client_bits:
                rest = re.sub(re.escape(bit), " ", rest, count=1, flags=re.I)
            cue = _DISCUSSED.search(u)
            tail = u[cue.end():] if cue else ""
            kept = [x for x in e.companies_add
                    if not any(g.grounded_name(x, b) for b in client_bits)
                    or g.grounded_name(x, rest) or (tail and g.grounded_name(x, tail))]
            if len(kept) != len(e.companies_add):
                dropped.append("companies_add")
            e.companies_add = kept
        for flag in ("corporate_access", "cc_internal_team"):
            if getattr(e, flag) is not None and not g.grounded_flag(flag, u):
                drop(flag)
        if e.notes:
            kept_notes = g.grounded_sentences(e.notes, u)
            if kept_notes != e.notes:
                dropped.append("notes")
            e.notes = kept_notes
        # Notes that just repeat the whole sentence add nothing when its details were already
        # put in their own fields (small models often copy the sentence into notes).
        if e.notes and any([e.fund_client, e.deal, e.date, e.time, e.topic, e.activity_format]) \
                and SequenceMatcher(None, e.notes.lower(), u.lower()).ratio() >= 0.75:
            drop("notes")
        # Rule-based supplement: research items the user named word-for-word, and catalog
        # companies named after an explicit "discussed / talked about" cue.
        have = {x.lower() for x in e.research_add}
        for o in scan_mentions(self.catalog, "research", u):
            if o.label.lower() not in have and not any(r.id == o.id for r in state.research):
                e.research_add.append(o.label)
        if (cue := _DISCUSSED.search(u)) and not e.companies_remove:
            tail = u[cue.end():]  # only names said after the cue count as discussed
            have = {x.lower() for x in e.companies_add}
            for o in scan_mentions(self.catalog, "companies", tail):
                if o.label.lower() not in have and not any(c.id == o.id for c in state.companies):
                    e.companies_add.append(o.label)
        self._rule_backups(e, u, state)
        return e, dropped

    @staticmethod
    def _separate_topic_from_deal(e: Extraction, u: str, state: FormSnapshot, drop) -> None:  # noqa: ANN001
        """Tag a Deal and Topic are different fields. Small models often put the deal's name in
        both ("about the widget deal" -> deal "widget deal" and topic "Widget Deal"). A name
        said once belongs to one field: the deal, unless the user called it the topic (and did
        not also ask for the tag). Other words in the topic stay ("Q3 Pricing For The Widget
        Deal" -> "Q3 Pricing")."""
        # A deal already in the form: only its own name ("Company - Deal name" -> "Deal name"),
        # so the company's name can still be part of a topic.
        deal_text = e.deal or (state.deal.label.split(" - ")[-1] if state.deal else None)
        if not e.topic or not deal_text:
            return
        deal_words = set(g.words(deal_text)) | {"deal", "deals"}
        topic_words = g.words(e.topic)
        if not topic_words or not any(w in deal_words for w in topic_words):
            return
        if _TOPIC_CUE.search(u):
            if _TAG_CUE.search(u):
                return            # "the topic is X, and tag it with X": the user asked for both
            if e.deal and g.coverage(e.deal, e.topic) >= 0.6:
                drop("deal")      # "the topic is the Northwind IPO": a topic, not a deal tag
                return
        # Take the deal's words out of the topic; keep what is left if it still says something.
        kept = [t for t in e.topic.split() if g.normalize(t) not in deal_words]
        while kept and g.normalize(kept[0]) in _TOPIC_EDGE | {""}:
            kept.pop(0)
        while kept and g.normalize(kept[-1]) in _TOPIC_EDGE | {""}:
            kept.pop()
        rest = " ".join(kept)
        if g.words(rest) and g.grounded_text(rest, u, 0.5):
            e.topic = rest
        else:
            drop("topic")

    def _rule_backups(self, e: Extraction, u: str, state: FormSnapshot) -> None:
        """Fill values the model left out when the user said them in a clear, fixed form.
        Each backup only fills an empty value; resolution and safety checks still apply."""
        if not e.date:
            # Pass the user's own words on; the normal parser resolves them.
            said = {resolve_date(m.group(0), self.today()).value: m.group(0) for m in _DATE_PHRASE.finditer(u)}
            said.pop(None, None)
            if len(said) == 1:
                e.date = next(iter(said.values()))
        if not e.time:
            said = {resolve_time(m.group(1)).value: m.group(1) for m in _TIME_PHRASE.finditer(u)}
            said.pop(None, None)
            if len(said) == 1:
                e.time = next(iter(said.values()))
        if not e.activity_format:
            fmts = g.formats_mentioned(u)
            if len(fmts) == 1:
                e.activity_format = fmts[0]
            elif g.meeting_kind_unclear(u) and len(fmts) == 2:
                self.meeting_kind_unclear = True
        if not e.fund_client and not state.fund_client:
            # A known client named right after "with / met / called ..." (word for word).
            for cue in _WITH_CUE.finditer(u):
                near = " ".join(u[cue.end():].split()[:5])
                hits = scan_mentions(self.catalog, "clients", near)
                labels = {o.label for o in hits}
                if len(labels) == 1:  # same-named people stay ambiguous and are asked about
                    e.fund_client = NameRef(name=labels.pop(), qualifier=None)
                    break

    # ------------------------------------------------------------- steps
    async def _update(self, args: dict) -> UpdateResult:
        res: UpdateResult = await self.actions.run("update_activity_fields", args)
        for c in res.clarifications:
            opts = await self.actions.run("request_clarification", {
                "field": c["field"], "heard": c["heard"], "candidate_ids": [o.id for o in c["candidates"]][:6]})
            if not any(p.kind == "choice" and p.field == c["field"] for p in self.pending):
                self.pending.append(Pending("choice", c["field"], clarification_question(c["field"], c["heard"], opts), opts,
                                            heard=c["heard"]))
            if c["field"] in LEARNABLE:
                self.unplaced[c["field"]] = c["heard"]
        for nf in res.not_found:
            if nf["field"] in LEARNABLE:
                self.unplaced[nf["field"]] = nf["heard"]
        state = self.port.current_state()
        for fld, heard in res.heard.items():
            value = getattr(state, fld, None)
            if fld in res.applied and value is not None:
                self.voice_pick[fld] = (heard, value.id)
                self.unplaced.pop(fld, None)
        for o in res.overwrites:
            self.pending.append(Pending("overwrite", o["field"], overwrite_question(o["field"], o["current"], o["proposed"]), patch=o["patch"]))
        self.asked.update(res.applied)
        if {"date", "time"} & set(res.applied):
            self.asked.add("datetime")
        if res.applied:
            self.save_prompted = False
        return res

    async def _review(self) -> TurnOutput:
        self.offer_review = False
        info = await self.actions.run("open_review", {})
        state = self.port.current_state()
        self.save_prompted = not info["problems"]
        return self._out(review_summary(state, info["problems"]), "review",
                         state="ready_for_review" if self.save_prompted else "listening")

    async def _submit(self, u: str) -> TurnOutput:
        r = await self.actions.run("submit_activity", {"user_words": u, "after_save_prompt": self.save_prompted})
        if r["submitted"]:
            self.save_prompted = False
            self.pending.clear()
            self.asked.clear()
            return self._out("Saved. The activity has been logged.", "saved")
        reason = r["reason"]
        if reason in ("review_required", "changed_since_review"):
            lead = "The form changed since the review, so let's look at it again." if reason == "changed_since_review" else ""
            out = await self._review()
            out.reply = f"{lead} {out.reply}".strip()
            return out
        if reason == "no_confirmation":
            return self._out("I need a clear confirmation to save. Say yes, save it.", "question", state="ready_for_review")
        if reason == "problems":
            return self._out("I can't save yet: " + "; ".join(f"{p['label']} {p['problem']}" for p in r["problems"]) + ".", "info")
        return self._out(f"The save failed: {r.get('error') or 'unknown error'}. Your form is unchanged.", "error")

    # ------------------------------------------------------------- replies
    def _compose(self, res: UpdateResult, prefix: list[str]) -> TurnOutput:
        state = self.port.current_state()
        parts = [p for p in prefix if p]
        if (done := describe_applied(res, state)):
            parts.append(done)
        parts.extend(describe_problems(res))
        q = self._next_question()
        if q:
            parts.append(q)
        elif res.applied and self.mode == "continuous":
            parts.append("Anything else, or shall I open the review?")
            self.offer_review = True
        if not parts:
            parts.append("I didn't change anything.")
        kind = "clarification" if self.pending else ("question" if q else "info")
        return self._out(" ".join(parts), kind, applied=res.applied)

    def _next_question(self) -> str | None:
        while self.pending:
            p = self.pending[0]
            if p.asked >= 2:  # asked twice already: stop nagging, leave it for the form
                self.pending.pop(0)
                self.actions.offered.pop(p.field, None)
                continue
            p.asked += 1
            return p.question
        state = self.port.current_state()
        if self.meeting_kind_unclear:
            self.meeting_kind_unclear = False
            if not self._filled("activity_format", state):
                self.asked.add("activity_format")
                return MEETING_KIND_QUESTION
        if self.mode == "guided":
            for f in GUIDED_ORDER:
                if f in self.asked or self._filled(f, state):
                    continue
                self.asked.add(f)
                if f == "datetime":
                    return GUIDED_QUESTIONS[f].format(when=f"{spoken_date(state.date)} at {spoken_time(state.time)}")
                return GUIDED_QUESTIONS[f]
            if not self.offer_review and not self.save_prompted:
                self.offer_review = True
                return "That's everything. Shall I open the review?"
            return None
        missing = missing_required(state)
        if "Fund Client / Company Exec" in missing and "fund_client" not in self.asked:
            self.asked.add("fund_client")
            return GUIDED_QUESTIONS["fund_client"]
        return None

    @staticmethod
    def _filled(f: str, s: FormSnapshot) -> bool:
        src = s.sources
        return {
            "fund_client": s.fund_client is not None,
            "activity_format": bool(s.activity_format) and src.get("activity_format") != "default",
            "topic": bool(s.topic),
            "datetime": src.get("date") != "default" or src.get("time") != "default",
            "companies": bool(s.companies),
            "research": bool(s.research),
            "notes": bool(s.notes_text),
        }.get(f, False)

    def _prompt_form(self) -> dict:
        s = self.port.current_state()
        form = {
            "client": s.fund_client.display if s.fund_client else None,
            "deal": s.deal.label if s.deal else None,
            "topic": s.topic or None,
            "format": s.activity_format if s.sources.get("activity_format") != "default" else None,
            "companies": [c.label for c in s.companies],
            "research": [r.label for r in s.research],
            "has_notes": bool(s.notes_text),
        }
        return {k: v for k, v in form.items() if v}  # only what is filled: shorter prompt

    def _out(self, reply: str, kind: str, state: State | None = None, applied: list[str] | None = None) -> TurnOutput:
        if kind in ("question", "clarification", "review"):
            self.last_question = reply
        if state is None:
            state = "needs_clarification" if self.pending else ("ready_for_review" if self.save_prompted else "listening")
        return TurnOutput(reply=reply, state=state, kind=kind, applied=applied or [])  # type: ignore[arg-type]

    def _remember(self, who: str, text: str) -> None:
        self.history.append((who, text[:300]))
        self.history = self.history[-6:]
