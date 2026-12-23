"""Relaxed input mode (STRICT_VALIDATION=false): any value is accepted."""

from datetime import date

import pytest

from app.tools import ToolHandler, build_tool_declarations
from app.validation import validate_snapshot
from tests.test_tools import FakeBrowser

pytestmark = pytest.mark.asyncio


@pytest.fixture
def setup(catalog):
    browser = FakeBrowser()
    return browser, ToolHandler(catalog, browser, lambda: date(2026, 12, 23), strict=False)


async def test_unknown_names_are_kept_as_said(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {
        "fund_client": "Acme Ventures", "tag_a_deal": "Project Falcon",
        "companies_add": ["Initech", "XYZ Finance"], "research_add": ["Crypto Primer"],
    })
    s = browser.state
    assert s.fund_client.label == "Acme Ventures" and s.fund_client.id.startswith("free:")
    assert s.deal.label == "Project Falcon"
    assert [c.label for c in s.companies] == ["Initech", "XYZ Finance"]
    assert s.companies[1].id == "co-002"  # catalog matches still resolve to the real option
    assert [x.label for x in s.research] == ["Crypto Primer"]
    assert len(r["kept_as_said"]) == 4


async def test_any_activity_format_and_long_topic(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"activity_format": "Site visit", "topic": "x" * 500})
    assert browser.state.activity_format == "Site visit"
    assert len(browser.state.topic) == 500


async def test_genuine_duplicates_still_ask(setup):
    browser, tools = setup
    r = await tools.handle("update_activity_fields", {"fund_client": "John Smith"})
    assert browser.state.fund_client is None and r["needs_clarification"]


async def test_free_values_are_not_duplicated(setup):
    browser, tools = setup
    await tools.handle("update_activity_fields", {"companies_add": ["Initech"]})
    r = await tools.handle("update_activity_fields", {"companies_add": ["initech"]})
    assert len(browser.state.companies) == 1 and r["skipped"]


async def test_save_allowed_without_required_fields(setup, catalog):
    browser, tools = setup
    browser.state.activity_format = ""
    assert validate_snapshot(browser.state, catalog, strict=False) == []
    await tools.handle("open_review", {})
    browser.speech.append("yes, save it")
    r = await tools.handle("submit_activity", {"user_confirmation": "yes, save it"})
    assert r["submitted"] is True


async def test_confirmation_still_required(setup):
    browser, tools = setup
    r = await tools.handle("submit_activity", {"user_confirmation": "yes"})
    assert r["submitted"] is False


async def test_relaxed_declarations_drop_format_enum():
    fmt = build_tool_declarations(False)[0]["parameters"]["properties"]["activity_format"]
    assert "enum" not in fmt
    assert "enum" in build_tool_declarations(True)[0]["parameters"]["properties"]["activity_format"]
