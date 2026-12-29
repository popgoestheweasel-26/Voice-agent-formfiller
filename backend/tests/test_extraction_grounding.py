"""Extraction schema validation and grounding checks."""

from datetime import date

import pytest

from app.assistant import grounding as g
from app.assistant.extraction import EXTRACTION_SCHEMA, ExtractionFailed, extract, parse_extraction
from tests.conftest import FakeLLM, blank

TODAY = date(2026, 12, 24)


def test_valid_json_parses():
    e = parse_extraction(blank(fund_client={"name": "ABC Capital", "qualifier": None}, time="3 PM"))
    assert e.fund_client.name == "ABC Capital" and e.time == "3 PM"


def test_json_inside_code_fence_parses():
    assert parse_extraction("```json\n" + blank(topic="X") + "\n```").topic == "X"


@pytest.mark.parametrize("raw", ["", "hello", "{not json}", "[1,2]", '{"intent": "delete_everything"}',
                                 '{"intent":"fill","client_id":"cli-001"}', '{"intent":"fill","clarification_choice":99}'])
def test_invalid_output_is_rejected(raw):
    with pytest.raises(ExtractionFailed):
        parse_extraction(raw)


def test_null_like_strings_become_none_and_lists_dedupe():
    e = parse_extraction(blank(topic="null", deal="  ", companies_add=["Apple", "apple", " "]))
    assert e.topic is None and e.deal is None and e.companies_add == ["Apple"]


def test_schema_forbids_extra_keys():
    assert EXTRACTION_SCHEMA["additionalProperties"] is False


async def test_extract_retries_once_then_fails():
    llm = FakeLLM("garbage", "more garbage")
    with pytest.raises(ExtractionFailed):
        await extract(llm, "sys", "user")
    assert len(llm.calls) == 2 and "previous reply was invalid" in llm.calls[1]


# -------------------------------------------------------------- grounding
def test_names_must_be_said():
    assert g.grounded_name("Rahul Sharma", "call with rahul sharma today")
    assert g.grounded_name("XYZ Finance", "we discussed xyz finanse")          # transcription typo
    assert not g.grounded_name("ABC Capital", "we discussed xyz finance")


def test_dates_and_times_must_be_said():
    assert g.grounded_date("yesterday", "it was yesterday", TODAY)
    assert g.grounded_date("2026-12-23", "the call was yesterday", TODAY)     # ISO of a said phrase
    assert not g.grounded_date("2026-12-24", "we discussed pricing", TODAY)   # copied from the form
    assert g.grounded_time("15:00", "at 3 p.m. we spoke")
    assert not g.grounded_time("15:00", "we spoke in the afternoon")


def test_format_must_be_said():
    assert g.grounded_format("Call", "I had a call with them")
    assert g.grounded_format("Meeting Online", "we spoke on zoom")
    assert not g.grounded_format("Meeting In-Person", "I had a call with them")
    assert g.formats_mentioned("a conference call") == ["Call"]


def test_formats_are_only_found_from_words_that_name_one():
    found = g.formats_mentioned
    assert found("we had a video call") == ["Meeting Online"]           # not a phone call
    assert found("a zoom call and a phone call") == ["Call", "Meeting Online"]
    assert found("met them in person") == ["Meeting In-Person"]
    assert found("an online meeting") == ["Meeting Online"]
    assert found("a client called Shadow Fund") == []                  # naming, not phoning
    # "meeting" alone could be either kind: both, so no single one is ever taken from it
    assert found("I had a meeting with them") == ["Meeting In-Person", "Meeting Online"]
    assert g.meeting_kind_unclear("we met yesterday")
    assert not g.meeting_kind_unclear("we met online yesterday")
    assert not g.grounded_format("Meeting In-Person", "I had a meeting with them")
    assert not g.grounded_format("Meeting Online", "I had a meeting with them")
    # "model" only as the activity, not in ordinary talk
    assert found("I sent them the model") == ["Model"]
    assert found("we discussed their business model") == []
    assert found("they want something bespoke") == ["Bespoke"]
    assert found("I emailed the team") == ["Email"]


def test_the_option_list_is_the_real_one():
    from app.form_spec import ACTIVITY_FORMATS, canonical_format, is_generic_meeting
    assert ACTIVITY_FORMATS == ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"]
    assert canonical_format("meeting online") == "Meeting Online"
    assert canonical_format(" Video  Call ") == "Meeting Online"
    assert canonical_format("in-person") == "Meeting In-Person"
    assert canonical_format("Meeting") is None and is_generic_meeting("Meeting")


def test_flags_need_explicit_words():
    assert g.grounded_flag("corporate_access", "mark this as corporate access")
    assert not g.grounded_flag("corporate_access", "we discussed access to capital")
    assert g.grounded_flag("cc_internal_team", "please cc the internal team")


def test_notes_must_come_from_the_user():
    said = "we discussed pricing and agreed to schedule another meeting"
    assert g.grounded_text("Discussed pricing; agreed to schedule another meeting.", said, 0.6)
    assert not g.grounded_text("Client was delighted with returns and doubled the mandate.", said, 0.6)


def test_naming_is_not_a_phone_call():
    from app.assistant.grounding import formats_mentioned
    assert formats_mentioned("Create a new client called Shadow Fund") == []
    assert formats_mentioned("I called Rahul yesterday") == ["Call"]
