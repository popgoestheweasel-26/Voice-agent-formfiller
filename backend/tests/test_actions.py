"""Allowlist and permission checks on the action layer (independent of any LLM)."""

from datetime import date

import pytest

from app.assistant.actions import ALLOWED_ACTIONS, ActionDenied, ActionExecutor, is_save_confirmation
from tests.conftest import FakeBrowser



@pytest.fixture
def ex(catalog):
    return ActionExecutor(catalog, FakeBrowser(), lambda: date(2026, 12, 24))


def test_allowlist_is_exactly_the_five_actions():
    assert set(ALLOWED_ACTIONS) == {"update_activity_fields", "request_clarification", "open_review",
                                    "submit_activity", "set_interaction_mode"}


@pytest.mark.parametrize("name", ["delete_client", "create_company", "run_sql", "shell", "read_file", "save_activity"])
async def test_unknown_actions_are_denied(ex, name):
    with pytest.raises(ActionDenied):
        await ex.run(name, {})


async def test_extra_arguments_are_rejected(ex):
    with pytest.raises(ActionDenied):
        await ex.run("update_activity_fields", {"sql": "DROP TABLE options"})
    with pytest.raises(ActionDenied):
        await ex.run("set_interaction_mode", {"mode": "admin"})


async def test_choice_must_have_been_offered(ex):
    with pytest.raises(ActionDenied):
        await ex.run("update_activity_fields", {"choose": {"fund_client": "cli-011"}})
    await ex.run("request_clarification", {"field": "fund_client", "heard": "Rahul Sharma", "candidate_ids": ["cli-011", "cli-012"]})
    await ex.run("update_activity_fields", {"choose": {"fund_client": "cli-011"}})
    assert ex.port.state.fund_client.id == "cli-011"


async def test_clarification_candidates_must_exist(ex):
    with pytest.raises(ActionDenied):
        await ex.run("request_clarification", {"field": "fund_client", "heard": "x", "candidate_ids": ["cli-011", "made-up"]})


async def test_submit_requires_review(ex):
    r = await ex.run("submit_activity", {"user_words": "yes save it"})
    assert r == {"submitted": False, "reason": "review_required"}


@pytest.mark.parametrize("words, prompted, ok", [
    ("Yes, save it.", False, True),
    ("confirm", False, True),
    ("yes", True, True),
    ("yes", False, False),
    ("sure", True, True),
    ("no, don't save", True, False),
    ("wait", True, False),
    ("yes but change the topic", True, False),
    ("", True, False),
])
def test_save_confirmation_words(words, prompted, ok):
    assert is_save_confirmation(words, prompted) is ok
