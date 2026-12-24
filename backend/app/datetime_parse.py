"""Deterministic date and time resolution for spoken expressions.

The model passes either an ISO value or the user's own phrase ("last Monday", "3 pm").
Resolving it here, against the user's local "today", keeps the result testable and stops
the model from silently guessing. Ambiguous input returns an error the assistant must ask
about; assumptions (such as an unstated year) are reported back so it can mention them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}
_MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
_NUM_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1,
}


@dataclass
class Parsed:
    value: str | None = None       # ISO date "YYYY-MM-DD" or time "HH:MM"
    assumption: str | None = None  # something the user should hear back
    error: str | None = None       # why it could not be resolved


def _clean(text: str) -> str:
    t = text.lower().strip().rstrip(".")
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"^(?:(?:on|at|the|it was|it's|around|about)\s+)+", "", t)
    return t


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def resolve_date(text: str, today: date) -> Parsed:
    t = _clean(text)
    if not t:
        return Parsed(error="empty date")

    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        d = _safe_date(int(m[1]), int(m[2]), int(m[3]))
        return Parsed(d.isoformat()) if d else Parsed(error=f"'{text}' is not a real date")

    simple = {
        "today": 0, "this morning": 0, "this afternoon": 0, "earlier today": 0, "tonight": 0,
        "yesterday": -1, "yesterday morning": -1, "yesterday afternoon": -1,
        "day before yesterday": -2, "the day before yesterday": -2, "tomorrow": 1,
    }
    if t in simple:
        return Parsed((today + timedelta(days=simple[t])).isoformat())

    if m := re.fullmatch(r"(\d+|" + "|".join(_NUM_WORDS) + r") (day|days|week|weeks) ago", t):
        n = int(m[1]) if m[1].isdigit() else _NUM_WORDS[m[1]]
        days = n * (7 if m[2].startswith("week") else 1)
        return Parsed((today - timedelta(days=days)).isoformat())

    if m := re.fullmatch(r"(last|this|next|past)? ?(" + "|".join(WEEKDAYS) + r")", t):
        target = WEEKDAYS.index(m[2])
        qualifier = m[1]
        delta_back = (today.weekday() - target) % 7
        if qualifier == "next":
            ahead = (target - today.weekday()) % 7 or 7
            return Parsed((today + timedelta(days=ahead)).isoformat(),
                          assumption="Interpreted 'next' as the coming one")
        if qualifier == "this":
            monday = today - timedelta(days=today.weekday())
            return Parsed((monday + timedelta(days=target)).isoformat())
        if qualifier in ("last", "past"):
            return Parsed((today - timedelta(days=delta_back or 7)).isoformat())
        # Bare weekday: the most recent one, today included.
        return Parsed((today - timedelta(days=delta_back)).isoformat())

    day = month = year = None
    if m := re.fullmatch(
        r"(\d{1,2})(?:st|nd|rd|th)?(?: of)? (" + _MONTH_RE + r")(?:,? (\d{4}))?", t
    ):
        day, month, year = int(m[1]), MONTHS[m[2]], m[3]
    elif m := re.fullmatch(
        r"(" + _MONTH_RE + r") (?:the )?(\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?", t
    ):
        day, month, year = int(m[2]), MONTHS[m[1]], m[3]
    elif m := re.fullmatch(r"(\d{1,2})-(" + _MONTH_RE + r")-(\d{4})", t):
        day, month, year = int(m[1]), MONTHS[m[2]], m[3]
    elif m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", t):
        a, b = int(m[1]), int(m[2])
        if a <= 12 and b <= 12 and a != b:
            return Parsed(error=f"'{text}' is ambiguous: day/month order unclear")
        day, month = (a, b) if a > 12 or a == b else (b, a)
        year = m[3]

    if day is None or month is None:
        return Parsed(error=f"could not understand the date '{text}'")

    if year is not None:
        d = _safe_date(int(year), month, day)
        return Parsed(d.isoformat()) if d else Parsed(error=f"'{text}' is not a real date")

    # No year given: activities are logged after the fact, so take the most recent
    # occurrence that is not in the future, and say so.
    d = _safe_date(today.year, month, day)
    if d is None:
        return Parsed(error=f"'{text}' is not a real date")
    if d > today:
        d = _safe_date(today.year - 1, month, day)
        if d is None:
            return Parsed(error=f"'{text}' is not a real date")
    return Parsed(d.isoformat(), assumption=f"No year was given; assumed {d.year}")


def resolve_time(text: str) -> Parsed:
    t = _clean(text).replace(".", ":") if not re.search(r"[ap]\.m\.?", text.lower()) else _clean(text)
    t = t.replace("a.m.", "am").replace("p.m.", "pm").replace("a.m", "am").replace("p.m", "pm")
    t = t.replace(" o'clock", "").replace(" oclock", "").strip()
    if not t:
        return Parsed(error="empty time")
    if t in ("noon", "midday", "12 noon"):
        return Parsed("12:00")
    if t == "midnight":
        return Parsed("00:00")

    if m := re.fullmatch(r"(\d{1,2})(?::(\d{2}))? ?(am|pm)", t):
        h, mi, ap = int(m[1]), int(m[2] or 0), m[3]
        if not 1 <= h <= 12 or mi > 59:
            return Parsed(error=f"'{text}' is not a valid time")
        h = (h % 12) + (12 if ap == "pm" else 0)
        return Parsed(f"{h:02d}:{mi:02d}")

    if m := re.fullmatch(r"(\d{1,2}):(\d{2})|(\d{2})(\d{2})(?: hours)?|(\d{1,2}) ?h(?:ours)?", t):
        if m[5] is not None:
            h, mi, explicit_24h = int(m[5]), 0, True
        elif m[3] is not None:
            h, mi, explicit_24h = int(m[3]), int(m[4]), True
        else:
            h, mi = int(m[1]), int(m[2])
            explicit_24h = m[1].startswith("0") or h == 0 or h >= 13
        if h > 23 or mi > 59:
            return Parsed(error=f"'{text}' is not a valid time")
        if not explicit_24h:
            return Parsed(error=f"'{text}' is ambiguous: AM or PM?")
        return Parsed(f"{h:02d}:{mi:02d}")

    if re.fullmatch(r"\d{1,2}", t):
        h = int(t)
        if 13 <= h <= 23:
            return Parsed(f"{h:02d}:00")
        return Parsed(error=f"'{text}' is ambiguous: AM or PM?")

    return Parsed(error=f"could not understand the time '{text}'")
