"""Single source of truth for the Activity form's fields and fixed option lists.

ACTIVITY_FORMATS is the real application's Activity Format list. The web screen loads it from
GET /api/meta, and the voice assistant maps spoken words onto it (assistant/grounding.py).
"""

from __future__ import annotations

ACTIVITY_FORMATS: list[str] = [
    "Call",
    "Email",
    "Meeting In-Person",
    "Meeting Online",
    "Model",
    "Bespoke",
]

# What the language model may write instead of the exact option, mapped onto it. Only names
# that point to exactly one format: a plain "meeting" could be in person or online, so it is
# not here (GENERIC_MEETING) and the assistant asks which one it was.
FORMAT_SYNONYMS: dict[str, str] = {
    "call": "Call",
    "phone call": "Call",
    "phone": "Call",
    "conference call": "Call",
    "email": "Email",
    "e-mail": "Email",
    "mail": "Email",
    "in person": "Meeting In-Person",
    "in-person": "Meeting In-Person",
    "in person meeting": "Meeting In-Person",
    "in-person meeting": "Meeting In-Person",
    "meeting in person": "Meeting In-Person",
    "face to face": "Meeting In-Person",
    "face-to-face meeting": "Meeting In-Person",
    "online": "Meeting Online",
    "online meeting": "Meeting Online",
    "meeting online": "Meeting Online",
    "virtual meeting": "Meeting Online",
    "video call": "Meeting Online",
    "video meeting": "Meeting Online",
    "video": "Meeting Online",
    "zoom": "Meeting Online",
    "zoom call": "Meeting Online",
    "teams call": "Meeting Online",
    "teams meeting": "Meeting Online",
    "model": "Model",
    "bespoke": "Bespoke",
}

# Words that only say "a meeting", not which kind. They never select a format on their own.
GENERIC_MEETING: tuple[str, ...] = ("meeting", "meetings", "met", "meet", "a meeting")


def canonical_format(value: str) -> str | None:
    """The option a written value names (exact, any case, or a synonym), else None."""
    v = " ".join(value.split()).lower()
    for f in ACTIVITY_FORMATS:
        if f.lower() == v:
            return f
    return FORMAT_SYNONYMS.get(v)


def is_generic_meeting(value: str) -> bool:
    return " ".join(value.split()).lower() in GENERIC_MEETING

OPTION_KINDS = ("clients", "deals", "companies", "research")

FIELD_LABELS: dict[str, str] = {
    "fund_client": "Fund Client / Company Exec",
    "corporate_access": "Corporate Access",
    "deal": "Tag a Deal",
    "date": "Date",
    "time": "Time",
    "topic": "Topic",
    "activity_format": "Activity Format",
    "companies": "Companies Discussed",
    "research": "Research Discussed",
    "cc_internal_team": "Cc Internal Team",
    "files": "Select Files",
    "notes": "Notes",
}

REQUIRED_FIELDS = ("fund_client", "activity_format")
MAX_FILES = 5
MAX_FILE_BYTES = 25 * 1024 * 1024
TOPIC_MAX_CHARS = 200
