"""Tool-handler tests with a fake browser that applies patches like the React store does."""

from datetime import date

import pytest

from app.schemas import FormSnapshot, Option
from app.tools import ToolHandler

pytestmark = pytest.mark.asyncio


class FakeBrowser:
    def __init__(self) -> None:
        self.state = FormSnapshot(date="2026-12-23", time="15:29", activity_format="Call",
                                  sources={"date": "default", "time": "default", "activity_format": "default"})
        self.actions: list[str] = []
        self.speech: list[str] | None = None
        self.mode = "continuous"

    def current_state(self) -> FormSnapshot:
        return self.state

    async def apply_patch(self, patch: dict) -> dict:
        s = self.state.model_copy(deep=True)
        applied = []
        for key in ("fund_client", "deal"):
            if key in patch:
                setattr(s, key, Option(**patch[key]))
                applied.append(key)
        for key in ("corporate_access", "cc_internal_team", "date", "time", "topic", "activity_format"):
            if key in patch:
                setattr(s, key, patch[key])
                applied.append(key)
        for field in ("companies", "research"):
            if f"{field}_add" in patch:
                getattr(s, field).extend(Option(**o) for o in patch[f"{field}_add"])
                applied.append(field)
            if f"{field}_remove" in patch:
                setattr(s, field, [o for o in getattr(s, field) if o.id not in patch[f"{field}_remove"]])
                applied.append(field)
        if "notes_html" in patch:
            s.notes_html = patch["notes_html"] if patch["notes_mode"] == "replace" else s.notes_html + patch["notes_html"]
            applied.append("notes")
        self.state = s
        return {"applied": applied}

    async def request_action(self, action: str, payload: dict) -> dict:
        self.actions.append(action)
        return {"ok": True, "id": "act-1"} if action == "submit" else {"ok": True}

    def user_speech_since_review(self) -> str:
        return " ".join(self.speech or [])

    def mark_review_opened(self) -> None:
        self.speech = []

    async def set_mode(self, mode: str) -> None:
        self.mode = mode


@pytest.fixture
def setup(catalog):
    browser = FakeBrowser()
    return browser, ToolHandler(catalog, browser, lambda: date(2026, 12, 23))


async def test_complete_sentence_fills_all_fields(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {
        "fund_client": "ABC Capital", "date": "today", "time": "3 PM",
        "topic": "Quarterly Investment Review", "activity_format": "Call",
        "companies_add": ["ABC Capital", "XYZ Finance"],
        "research_add": ["Equity Research - European Banks Update"],
    })
    s = browser.state
    assert s.fund_client.id == "cli-001"
    assert (s.date, s.time, s.topic) == ("2026-12-23", "15:00", "Quarterly Investment Review")
    assert [c.id for c in s.companies] == ["co-001", "co-002"]
    assert [x.id for x in s.research] == ["res-002"]
    assert r["missing_required"] == []


async def test_ambiguous_client_is_not_filled(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {"fund_client": "John Smith"})
    assert browser.state.fund_client is None
    assert len(r["needs_clarification"][0]["candidates"]) == 2
    assert "Fund Client / Company Exec" in r["missing_required"]


async def test_unknown_values_are_reported_not_invented(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {"tag_a_deal": "Imaginary Merger", "activity_format": "Carrier pigeon"})
    assert browser.state.deal is None and browser.state.activity_format == "Call"
    assert r["not_found"] and r["invalid"]


async def test_duplicate_company_is_skipped(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"companies_add": ["Contoso"]})
    r = await tools.handle("update_activity_fields", {"companies_add": ["Contoso Ltd"]})
    assert len(browser.state.companies) == 1 and r["skipped"]


async def test_correction_swaps_company(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"companies_add": ["XYZ Finance"]})
    await tools.handle("update_activity_fields", {"companies_remove": ["XYZ Finance"], "companies_add": ["XYZ Financial Group"]})
    assert [c.id for c in browser.state.companies] == ["co-003"]


async def test_unmentioned_fields_are_preserved(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"topic": "Portfolio Strategy"})
    await tools.handle("update_activity_fields", {"date": "yesterday"})
    assert browser.state.topic == "Portfolio Strategy" and browser.state.date == "2026-12-22"
    assert browser.state.time == "15:29"


async def test_ambiguous_time_is_not_filled(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {"time": "3:30"})
    assert browser.state.time == "15:29" and r["invalid"]


async def test_corporate_access_only_when_explicit(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"topic": "x"})
    assert browser.state.corporate_access is False
    await tools.handle("update_activity_fields", {"corporate_access": True})
    assert browser.state.corporate_access is True


async def test_notes_are_sanitised_and_appended(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"notes_html": "<p>First</p>"})
    await tools.handle("update_activity_fields", {"notes_html": "<p>Second</p><script>x</script>"})
    assert browser.state.notes_html == "<p>First</p><p>Second</p>"


async def test_submit_requires_review_and_confirmation(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"fund_client": "ABC Capital"})
    r = await tools.handle("submit_activity", {"user_confirmation": "yes"})
    assert r["submitted"] is False  # no review yet

    await tools.handle("open_review", {})
    r = await tools.handle("submit_activity", {"user_confirmation": "yes"})
    assert r["submitted"] is False  # user has not actually said anything since review

    browser.speech.append("Yes, please save it.")
    r = await tools.handle("submit_activity", {"user_confirmation": "Yes, please save it."})
    assert r["submitted"] is True and "submit" in browser.actions


async def test_submit_rejected_if_form_changed_after_review(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"fund_client": "ABC Capital"})
    await tools.handle("open_review", {})
    await tools.handle("update_activity_fields", {"topic": "Changed"})
    browser.speech.append("yes save")
    r = await tools.handle("submit_activity", {"user_confirmation": "yes save"})
    assert r["submitted"] is False and "changed" in r["reason"]


async def test_submit_rejected_when_user_declines(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"fund_client": "ABC Capital"})
    await tools.handle("open_review", {})
    browser.speech.append("No, wait, change the topic first.")
    r = await tools.handle("submit_activity", {"user_confirmation": "no"})
    assert r["submitted"] is False
