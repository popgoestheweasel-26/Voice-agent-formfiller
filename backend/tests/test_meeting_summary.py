"""Meeting summaries: structure, length strategy, caching, and above all that nothing the
transcript does not support reaches the user.

The model is faked: each test gives it the output a small model typically produces,
including the mistakes it typically makes (a suggestion written up as a decision, an owner
guessed, a deadline or a number invented), and checks what the user would see.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.meetings.summarize import (
    CONTEXT_LINES, EditedSummary, apply_edit, chunk_budget, prompt_lines, split_parts, summarize, upgrade,
)
from app.meetings.verify import Verifier, names, numbers, requested_tasks, words
from app.providers.base import ProviderError


class FakeLLM:
    model = "fake-model"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls: list[tuple[str, str, dict, dict]] = []

    async def complete_json(self, system, user, schema, **kw):  # noqa: ANN001
        self.calls.append((system, user, schema, kw))
        out = self.outputs.pop(0) if self.outputs else {}
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, str) else json.dumps(out)


class DictCache:
    def __init__(self):
        self.d: dict = {}

    def get_part(self, mid, key):  # noqa: ANN001
        return self.d.get((mid, key))

    def put_part(self, mid, key, value):  # noqa: ANN001
        self.d[(mid, key)] = value


def segs(lines: list[str], every: float = 6.0) -> list[dict]:
    return [{"idx": i, "start_s": i * every, "end_s": i * every + 5, "text": t} for i, t in enumerate(lines)]


def run(coro):  # noqa: ANN001
    return asyncio.run(coro)


def texts(items: list[dict]) -> list[str]:
    return [i["text"] for i in items]


def whole(**over) -> dict:
    base = {"title": "", "overview": "", "outcome": "", "topics": [], "decisions": [], "proposals": [],
            "action_items": [], "questions": [], "notes": []}
    base.update(over)
    return base


PRODUCT_SYNC = [
    "Good morning everyone, this is the weekly product sync for the mobile app.",
    "First item is the release date. QA found two crash bugs in the checkout screen last week.",
    "Anita, can you give us an update on those?",
    "Yes. The first crash is fixed. The second one only happens on older Android phones, and we are still looking at it.",
    "Okay. Given that, I think we should move the release from the tenth to the seventeenth of January.",
    "I agree. Let's move the release to January seventeenth. Everyone okay with that? Great, that's decided.",
    "Second item, the pricing page. Marketing wants to show the annual plan first.",
    "Vikram, can you prepare the new pricing page design by Friday?",
    "Sure, I will send the design by Friday.",
    "We also need the updated screenshots for the app store. Anita, could you take that after the crash fix?",
    "Yes, I will do the screenshots next week.",
    "One thing we haven't settled is whether the free trial should be seven days or fourteen days.",
    "Let's leave that open and ask the sales team for data first.",
    "Last item. Support tickets went down by twenty percent this month after the new help center launched.",
    "That's great news. Okay, that's everything for today. Thanks everyone.",
]

ARCH_REVIEW = [
    "Okay, let's start the architecture review for the payments service.",
    "Right now the p95 latency is 350 milliseconds and we want it under 200.",
    "Most of the time goes into the fraud check, which calls the vendor API synchronously.",
    "Maybe we should move the fraud check to a Kafka queue and make it asynchronous.",
    "That could work, but then we need a fallback if the queue is down. Let's think about it more.",
    "Another option is caching the vendor responses in Redis for ten minutes.",
    "I'm not sure the vendor allows caching. Someone needs to check the contract.",
    "The database is also at 85 percent CPU during peak hours, which is a risk for Black Friday.",
    "Priya, can you write up both options with cost estimates by next Thursday?",
    "Sure, I'll have it ready by Thursday.",
    "Do we know what the budget is for this quarter?",
    "[unclear]",
    "I don't know, we need to ask finance.",
    "Okay, let's meet again after Priya's write-up. Thanks everyone.",
]


# ----------------------------------------------------------- strategy
def test_nothing_said_needs_no_model_call():
    llm = FakeLLM()
    out = run(summarize([], llm))
    assert llm.calls == [] and "No clear speech" in out["overview"] and out["action_items"] == []
    out = run(summarize(segs(["[unclear]", "[unclear]"]), llm))
    assert llm.calls == [] and out["decisions"] == []


def test_short_meeting_is_one_call_with_the_form_assistants_context_size():
    llm = FakeLLM(whole(title="Mobile app sync", overview="Weekly product sync for the mobile app."))
    out = run(summarize(segs(PRODUCT_SYNC), llm, num_ctx=4096, timeout_s=900))
    assert len(llm.calls) == 1
    system, user, schema, kw = llm.calls[0]
    assert "[1] Good morning everyone" in user and "[15] That's great news" in user
    assert "title" in schema["properties"] and "action_items" in schema["required"]
    assert kw["num_ctx"] == 4096 and kw["timeout_s"] == 900 and kw["num_predict"] <= 1000
    assert "Never add names, numbers, dates, owners, deadlines" in system
    assert out["title"] == "Mobile app sync" and out["parts"] == 1 and out["version"] == 2


def test_filler_words_are_removed_before_the_model_reads_the_transcript():
    lines = prompt_lines(segs(["Um, so, uh, the budget is, erm, fine.", "Hmm."]))
    assert lines == [(0, "[1] so, the budget is, fine.")]


def test_long_meeting_parts_then_one_small_call_for_the_overview():
    topics = ["rollout plan", "budget", "hiring", "security audit"]
    lines = [f"Item {i}: we discussed the {topics[i % 4]} in detail, including timelines and owners." * 2 for i in range(120)]
    parts = split_parts(prompt_lines(segs(lines)), chunk_budget(4096))
    assert len(parts) >= 3
    outputs = [whole(topics=[{"title": "Budget", "points": ["We discussed the budget in detail, including timelines."]}],
                     decisions=[]) for _ in parts]
    llm = FakeLLM(*outputs, {"title": "Planning review", "overview": "The team discussed the rollout plan and budget.", "outcome": ""})
    out = run(summarize(segs(lines), llm, num_ctx=4096))
    assert len(llm.calls) == len(parts) + 1                                 # one call per part + overview
    part_calls = llm.calls[:-1]
    for i, (_, user, schema, _) in enumerate(part_calls):
        assert f"part {i + 1} of {len(parts)}" in user and "title" not in schema["properties"]
        own = "\n".join(t for _, t in parts[i])
        assert own in user and len(own) <= chunk_budget(4096)               # each part fits the context
        if i:                                                               # the end of the previous part, as context
            assert "Earlier (context only)" in user and parts[i - 1][-1][1] in user
    assert "[1] Item 0" in part_calls[0][1] and "[120] Item 119" in part_calls[-1][1]   # nothing dropped
    assert "Notes:" in llm.calls[-1][1] and "Planning review" == out["title"]
    assert len(out["topics"]) == 1 and len(out["topics"][0]["points"]) == 1     # the same point from every part: once


def test_parts_already_summarised_are_not_summarised_again():
    lines = [f"Line {i}: the migration runbook needs a rollback section and a timeline." for i in range(200)]
    n = len(split_parts(prompt_lines(segs(lines)), chunk_budget(4096)))
    cache = DictCache()
    first = FakeLLM()
    run(summarize(segs(lines), first, num_ctx=4096, cache=cache, meeting_id="m1"))
    assert len(first.calls) == n + 1
    again = FakeLLM()
    run(summarize(segs(lines), again, num_ctx=4096, cache=cache, meeting_id="m1"))
    assert len(again.calls) == 1                                            # only the overview


def test_bad_model_output_is_retried_then_reported():
    llm = FakeLLM("not json", whole(title="Sync"))
    assert run(summarize(segs(PRODUCT_SYNC), llm))["title"] == "Sync"
    with pytest.raises(ProviderError):
        run(summarize(segs(PRODUCT_SYNC), FakeLLM("x", "[1, 2]")))
    with pytest.raises(ProviderError):
        run(summarize(segs(PRODUCT_SYNC), FakeLLM(ProviderError("Ollama is not reachable"))))


# ------------------------------------------------------------ accuracy
def test_a_correct_summary_passes_the_check_unchanged():
    model = whole(
        title="Mobile app weekly sync",
        overview="Weekly product sync for the mobile app: release date, pricing page and support.",
        outcome="The release moves to January 17.",
        topics=[
            {"title": "Release date", "points": ["QA found two crash bugs in the checkout screen.",
                                                 "The first crash is fixed; the second only happens on older Android phones."]},
            {"title": "Pricing page", "points": ["Marketing wants to show the annual plan first."]},
            {"title": "Support", "points": ["Support tickets went down 20% this month after the new help center launched."]},
        ],
        decisions=["Move the release to January 17."],
        proposals=[],
        action_items=[{"task": "Prepare the new pricing page design", "owner": "Vikram", "deadline": "by Friday"},
                      {"task": "Do the app store screenshots", "owner": "Anita", "deadline": "next week"},
                      {"task": "Ask the sales team for data on the free trial", "owner": None, "deadline": None}],
        questions=["Should the free trial be seven or fourteen days?"],
        notes=[],
    )
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(model)))
    assert out["check"]["removed"] == [] and out["check"]["changed"] == []
    assert texts(out["decisions"]) == ["Move the release to January 17."]
    assert out["outcome"] == "The release moves to January 17."
    assert [(a["task"], a["owner"], a["deadline"], a["status"]) for a in out["action_items"]] == [
        ("Prepare the new pricing page design", "Vikram", "by Friday", "Agreed"),
        ("Do the app store screenshots", "Anita", "next week", "Agreed"),
        ("Ask the sales team for data on the free trial", None, None, "Agreed"),
    ]
    assert [len(t["points"]) for t in out["topics"]] == [2, 1, 1]
    # Every statement points at the lines that support it (segment idx).
    assert 5 in out["decisions"][0]["lines"] and 7 in out["action_items"][0]["lines"]
    assert out["questions"][0]["lines"] == [11]


def test_suggestions_are_not_turned_into_decisions_and_invented_details_are_removed():
    model = whole(
        title="Payments service architecture review",
        overview="The team decided to move the fraud check to Kafka.",          # nothing was decided
        outcome="Kafka was approved.",
        topics=[
            {"title": "Latency", "points": ["The p95 latency is 350 ms; the goal is under 200 ms.",
                                            "The fraud check calls the vendor API synchronously.",
                                            "Latency dropped to 180 ms after the last release."]},     # invented number
            {"title": "Database", "points": ["The database runs at 85% CPU at peak, a risk for Black Friday."]},
            {"title": "Mobile", "points": ["Sanjay will rebuild the iOS app in Swift."]},             # never said
        ],
        decisions=["Move the fraud check to a Kafka queue.",                    # only suggested
                   "Cache vendor responses in Redis for ten minutes."],         # only an option
        proposals=[],
        action_items=[
            {"task": "Write up both options with cost estimates", "owner": "Priya", "deadline": "by next Thursday"},
            {"task": "Check the vendor contract about caching", "owner": "Priya", "deadline": "by Friday"},  # owner/deadline guessed
            {"task": "Ask finance about the quarterly budget", "owner": None, "deadline": None},
            {"task": "Reduce p95 latency to 150 milliseconds", "owner": "Rahul", "deadline": "end of month"},  # invented
            {"task": "Implement the Kafka queue", "owner": "Priya", "deadline": None},  # discussed, never assigned
        ],
        questions=["What is the budget for this quarter?", "Does the vendor allow caching?",
                   "Should the team hire more engineers?"],                     # never raised
        notes=["The vendor charges 2 cents per call."],                         # invented
    )
    out = run(summarize(segs(ARCH_REVIEW), FakeLLM(model)))

    assert out["decisions"] == []                                               # C: nothing was agreed
    assert texts(out["proposals"]) == ["Move the fraud check to a Kafka queue.",
                                       "Cache vendor responses in Redis for ten minutes."]
    assert out["outcome"] is None
    assert "decided" not in out["overview"] and out["overview"].startswith("The meeting covered")

    tasks = {a["task"]: a for a in out["action_items"]}
    assert set(tasks) == {"Write up both options with cost estimates", "Check the vendor contract about caching",
                          "Ask finance about the quarterly budget"}
    assert (tasks["Write up both options with cost estimates"]["owner"], tasks["Write up both options with cost estimates"]["deadline"],
            tasks["Write up both options with cost estimates"]["status"]) == ("Priya", "by next Thursday", "Agreed")
    assert tasks["Check the vendor contract about caching"]["owner"] is None        # "someone needs to…"
    assert tasks["Check the vendor contract about caching"]["deadline"] is None
    assert tasks["Check the vendor contract about caching"]["status"] == "Open"
    assert tasks["Ask finance about the quarterly budget"]["status"] == "Open"

    points = [p["text"] for t in out["topics"] for p in t["points"]]
    assert "The p95 latency is 350 ms; the goal is under 200 ms." in points    # technical details kept
    assert "The database runs at 85% CPU at peak, a risk for Black Friday." in points
    assert not any("180" in p or "Swift" in p for p in points)
    assert texts(out["questions"]) == ["What is the budget for this quarter?", "Does the vendor allow caching?"]
    assert out["notes"] == []

    removed = {r["text"]: r["reason"] for r in out["check"]["removed"]}
    assert "Latency dropped to 180 ms after the last release." in removed
    assert "Reduce p95 latency to 150 milliseconds" in removed
    assert removed["Implement the Kafka queue"] == "nobody was asked to do it or agreed to do it"
    changed = " | ".join(c["change"] for c in out["check"]["changed"])
    assert "listed as a proposal" in changed and "owner 'Priya' was not named for this task" in changed
    assert "deadline 'by Friday' was not said" in changed


HIRING = [
    "Thanks for joining. Today is about the Q1 hiring plan for the platform team.",
    "We have budget for three engineers, two backend and one SRE.",
    "I'd like to open the SRE role first because on-call is getting heavy.",
    "Hmm, I'm not sure. The backend roadmap might need people sooner.",
    "Maybe we could hire contractors for the backend work in the meantime?",
    "Possibly. I don't want to decide that today without the cost numbers.",
    "Okay. Someone should get quotes from the two agencies we used last year.",
    "Also the job description for the SRE role still mentions Kubernetes 1.24, that needs updating.",
    "I can update the job description.",
    "Great. The interview loop is four rounds right now, which candidates say is too long.",
    "Should we cut it to three rounds? Let's discuss that with HR next week.",
    "One more thing, the offer for Daniel expires on Friday, we need an answer from finance before then.",
    "[unclear]",
    "Okay, let's wrap up there.",
]


def test_mistakes_seen_from_the_real_small_model_are_caught():
    """Outputs qwen2.5:1.5b actually gave for these meetings (eval run), reduced to the mistakes."""
    sync = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(
        decisions=["The release date was moved to January 17th.",
                   "Vikram will prepare the new pricing page design by Friday.",
                   "Support tickets went down 20% after the new help center launched."],  # a fact
        proposals=["QA will fix the second crash bug."],  # invented: they are "still looking at it"
        action_items=[{"task": "Move the release date to January 17th.", "owner": "QA", "deadline": ""},
                      {"task": "Prepare the new pricing page design by Friday.", "owner": "Vikram", "deadline": "Friday"}],
        # The meeting stated this as a fact; nobody asked it.
        questions=["What is the impact of the new help center on support tickets?",
                   "Should the free trial be seven days or fourteen days?"],
    )), num_ctx=4096))
    assert texts(sync["decisions"]) == ["The release date was moved to January 17th."]
    # Vikram's task is an action item, not a "proposal"; the release move is a decision, not a task.
    assert sync["proposals"] == []
    assert [(t["task"], t["owner"]) for t in sync["action_items"]] == [
        ("Prepare the new pricing page design by Friday.", "Vikram")]
    assert texts(sync["questions"]) == ["Should the free trial be seven days or fourteen days?"]
    removed = {r["text"]: r["reason"] for r in sync["check"]["removed"]}
    assert removed["QA will fix the second crash bug."] == "nobody proposed it"
    assert removed["Support tickets went down 20% after the new help center launched."] == "nobody proposed it"
    assert "What is the impact of the new help center on support tickets?" in removed
    assert sync["check"]["kept"] == 3

    hiring = run(summarize(segs(HIRING), FakeLLM(whole(
        action_items=[{"task": "Update the job description for the SRE role.", "owner": "", "deadline": ""}],
        questions=["What is the reason for the SRE role being opened first?",
                   "Should the interview loop be cut to three rounds?"],
    )), num_ctx=4096))
    # "I can update the job description." is a commitment, from someone who did not say their name.
    assert [(t["task"], t["owner"], t["status"]) for t in hiring["action_items"]] == [
        ("Update the job description for the SRE role.", None, "Agreed")]
    # "open the SRE role" is not an open question; "Should we cut it to three rounds?" is.
    assert texts(hiring["questions"]) == ["Should the interview loop be cut to three rounds?"]


def test_a_deadline_the_model_rewrote_as_a_date_is_taken_from_the_words_said():
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(action_items=[
        {"task": "Vikram: Prepare the new pricing page design", "owner": "Vikram", "deadline": "2023-04-14"}],
    ))))
    [task] = [t for t in out["action_items"] if t["owner"] == "Vikram"]
    assert (task["task"], task["deadline"]) == ("Prepare the new pricing page design", "by Friday")
    changes = [c["change"] for c in out["check"]["changed"]]
    assert any("2023-04-14" in c for c in changes) and any("taken from the words said" in c for c in changes)


def test_a_topic_point_cannot_claim_an_agreement_that_was_not_made():
    out = run(summarize(segs(ARCH_REVIEW), FakeLLM(whole(topics=[{"title": "Queueing", "points": [
        "The team agreed to move the fraud check to a Kafka queue.",
        "Moving the fraud check to a Kafka queue needs a fallback if the queue is down."]}]))))
    assert [p["text"] for t in out["topics"] for p in t["points"]] == [
        "Moving the fraud check to a Kafka queue needs a fallback if the queue is down."]
    assert any("no agreement was recorded" in r["reason"] for r in out["check"]["removed"])


def test_an_agreement_that_repeats_the_decision_counts_wherever_it_was_said():
    lines = ["Let's look at the hiring plan in more detail now.", "We need two backend engineers.",
             "The interview loop is too long.", "Candidates keep dropping out.", "Okay, so for the hiring plan the plan is agreed.",
             "Maybe we should move the fraud check to Kafka.", "Let's think about it.", "I agree the fraud check is slow."]
    out = run(summarize(segs(lines), FakeLLM(whole(decisions=["Plan agreed for the hiring plan.",
                                                             "Move the fraud check to Kafka."]))))
    assert texts(out["decisions"]) == ["Plan agreed for the hiring plan."]
    assert texts(out["proposals"]) == ["Move the fraud check to Kafka."]


def test_who_a_task_involves_is_not_its_owner():
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(action_items=[
        {"task": "Ask the sales team for data on the free trial", "owner": "Sales team", "deadline": ""}]))))
    [task] = [t for t in out["action_items"] if "sales team" in t["task"]]
    assert task["owner"] is None
    assert any("who the task involves" in c["change"] for c in out["check"]["changed"])


def test_check_details_say_where_a_downgraded_decision_went():
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(
        decisions=["Vikram will prepare the new pricing page design by Friday."],
        action_items=[{"task": "Vikram will prepare the new pricing page design by Friday.", "owner": "Vikram",
                       "deadline": "Friday"}]))))
    assert out["proposals"] == []
    assert [c["change"] for c in out["check"]["changed"] if c["section"] == "decisions"] == [
        "it is a task, so it is listed under action items"]


def test_owner_of_a_vaguely_worded_request_is_taken_from_the_words_said():
    # Seen live: the model gave Anita's task to Vikram. "Anita, could you take that…?" "Yes, I will…"
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(action_items=[
        {"task": "Send updated screenshots for App Store by next week.", "owner": "Vikram", "deadline": "next week"}]))))
    [task] = [t for t in out["action_items"] if "screenshots" in t["task"]]
    assert (task["owner"], task["deadline"], task["status"]) == ("Anita", "next week", "Agreed")
    changes = [c["change"] for c in out["check"]["changed"]]
    assert "owner 'Vikram' was not named for this task, so it is not specified" in changes
    assert "owner 'Anita' taken from the words said" in changes
    # A vague request is never a task by itself.
    assert all(not t.get("vague") for t in out["action_items"])


def test_owner_is_never_taken_from_who_was_talking():
    lines = ["Thanks Rahul, that was a useful update on the budget.", "I'll send the meeting notes to everyone tonight."]
    model = whole(action_items=[{"task": "Send the meeting notes to everyone", "owner": "Rahul", "deadline": "tonight"}])
    a = run(summarize(segs(lines), FakeLLM(model)))["action_items"][0]
    assert (a["owner"], a["deadline"], a["status"]) == (None, "tonight", "Agreed")


def test_tasks_the_model_missed_are_taken_from_the_words_said():
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(title="Sync"))))
    assert [(a["task"], a["owner"], a["deadline"], a["status"]) for a in out["action_items"]] == [
        ("Prepare the new pricing page design", "Vikram", "by Friday", "Agreed")]
    # "Anita, can you give us an update on those?" was answered on the spot: not a task.
    assert requested_tasks(segs(PRODUCT_SYNC)[:4]) == []


def test_repeated_points_are_merged_and_not_repeated_across_sections():
    model = whole(
        decisions=["Move the release to January 17.", "Move the release to January 17th."],
        notes=["The release moves to January 17.", "Support tickets went down by twenty percent this month."],
    )
    out = run(summarize(segs(PRODUCT_SYNC), FakeLLM(model)))
    assert len(out["decisions"]) == 1
    assert texts(out["notes"]) == ["Support tickets went down by twenty percent this month."]


def test_statements_about_unclear_speech_are_not_guessed():
    lines = ["The vendor quote came in at [unclear].", "[unclear]", "We will review it next week."]
    model = whole(notes=["The vendor quote came in at 40,000 dollars."])
    out = run(summarize(segs(lines), FakeLLM(model)))
    assert out["notes"] == [] and "40000" in out["check"]["removed"][0]["reason"]
    assert "never guess" in prompt_text(lines)


def prompt_text(lines: list[str]) -> str:
    llm = FakeLLM(whole())
    run(summarize(segs(lines), llm))
    return llm.calls[0][0]


# ---------------------------------------------------------- the checker
def test_numbers_are_compared_however_they_were_said():
    assert numbers("twenty percent") == numbers("20%") == {"20"}
    assert numbers("the seventeenth of January") == numbers("January 17th") == {"17"}
    assert numbers("twenty-five") == numbers("25") == {"25"}
    assert numbers("2.4M users") == {"2.4"} and "million" in words("2.4M")
    assert numbers("1,500 tickets") == {"1500"}
    assert numbers("the first crash and the second crash") == set()     # ordinals in speech, not figures


def test_names_are_capitalised_words_inside_a_sentence():
    assert names("Move the release to January 17, Vikram said.") == {"january", "vikram"}
    assert names("Kafka was approved.") == set()                         # sentence start: could be any word
    assert names("We use Kafka and Redis.") == {"kafka", "redi"}


def test_verifier_keeps_evidence_lines_for_each_statement():
    v = Verifier(segs(PRODUCT_SYNC))
    kept = v.statements("notes", ["Support tickets went down by 20% after the new help center launched."])
    assert kept == [{"text": "Support tickets went down by 20% after the new help center launched.", "lines": [13]}]


# --------------------------------------------------------- older shape / edits
def test_summaries_from_the_earlier_version_are_shown_in_the_new_shape():
    old = {"title": "Q3", "overview": "Pipeline review.", "key_points": ["Up 10%"], "decisions": ["Launch in March"],
           "action_items": [{"task": "Send deck", "owner": "Rahul", "due": "Friday"}], "open_questions": ["Pricing?"]}
    new = upgrade(old)
    assert new["version"] == 2 and new["decisions"] == [{"text": "Launch in March", "lines": []}]
    assert new["action_items"][0]["deadline"] == "Friday" and new["questions"][0]["text"] == "Pricing?"
    assert "Summarise again" in new["warnings"][0]


def test_a_summary_edited_by_hand_is_kept_as_typed():
    current = run(summarize(segs(PRODUCT_SYNC), FakeLLM(whole(decisions=["Move the release to January 17."]))))
    edit = EditedSummary(title="Sync", overview="Edited.", decisions=[{"text": "Release on January 24", "lines": []}],
                         action_items=[{"task": "Book QA", "owner": "Meera", "deadline": None, "status": "Agreed"},
                                       {"task": "  ", "owner": None}])
    out = apply_edit(current, edit)
    assert out["edited"] is True and out["overview"] == "Edited."
    assert texts(out["decisions"]) == ["Release on January 24"] and len(out["action_items"]) == 1
    assert out["check"] == current["check"]                             # what the check did is still shown
