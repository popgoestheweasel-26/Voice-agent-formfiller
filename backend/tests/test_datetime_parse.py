from datetime import date

import pytest

from app.datetime_parse import resolve_date, resolve_time

TODAY = date(2026, 12, 23)  # a Wednesday


@pytest.mark.parametrize(
    "spoken, expected",
    [
        ("today", "2026-12-23"),
        ("Yesterday", "2026-12-22"),
        ("the day before yesterday", "2026-12-21"),
        ("23 December 2026", "2026-12-23"),
        ("December 23rd, 2026", "2026-12-23"),
        ("23-Dec-2026", "2026-12-23"),
        ("2026-12-01", "2026-12-01"),
        ("last Monday", "2026-12-21"),
        ("last Wednesday", "2026-12-16"),
        ("Monday", "2026-12-21"),
        ("on Wednesday", "2026-12-23"),
        ("this Friday", "2026-12-25"),
        ("3 days ago", "2026-12-20"),
        ("a week ago", "2026-12-16"),
        ("25/12/2026", "2026-12-25"),
    ],
)
def test_dates(spoken, expected):
    assert resolve_date(spoken, TODAY).value == expected


def test_missing_year_assumes_most_recent_past():
    p = resolve_date("15th of January", TODAY)
    assert p.value == "2026-01-15" and "2026" in p.assumption
    p = resolve_date("24 December", TODAY)
    assert p.value == "2025-12-24"


def test_ambiguous_numeric_date():
    assert resolve_date("03/04/2026", TODAY).error


def test_impossible_date():
    assert resolve_date("31 February 2026", TODAY).error


@pytest.mark.parametrize(
    "spoken, expected",
    [
        ("3 PM", "15:00"),
        ("3pm", "15:00"),
        ("3:30 p.m.", "15:30"),
        ("3.30pm", "15:30"),
        ("15:00", "15:00"),
        ("09:15", "09:15"),
        ("1500 hours", "15:00"),
        ("noon", "12:00"),
        ("12 am", "00:00"),
        ("at 11 am", "11:00"),
        ("17", "17:00"),
    ],
)
def test_times(spoken, expected):
    assert resolve_time(spoken).value == expected


@pytest.mark.parametrize("spoken", ["3", "3:30", "half past something"])
def test_ambiguous_or_unknown_time(spoken):
    assert resolve_time(spoken).error
