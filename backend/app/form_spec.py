"""Single source of truth for the Activity form's fields and fixed option lists.

The screenshot only shows "Call" as an Activity Format value. The rest of this list is a
placeholder for the demo: replace it with the real application's option list.
"""

from __future__ import annotations

ACTIVITY_FORMATS: list[str] = [
    "Call",
    "Meeting",
    "Video Call",
    "Conference",
    "Roadshow",
    "Email",
    "Event",
]

# Spoken words that map onto a format. Only used when the word is unambiguous.
FORMAT_SYNONYMS: dict[str, str] = {
    "call": "Call",
    "phone call": "Call",
    "phone": "Call",
    "conference call": "Call",
    "meeting": "Meeting",
    "in person meeting": "Meeting",
    "in-person meeting": "Meeting",
    "face to face": "Meeting",
    "video call": "Video Call",
    "video": "Video Call",
    "zoom": "Video Call",
    "teams call": "Video Call",
    "conference": "Conference",
    "roadshow": "Roadshow",
    "road show": "Roadshow",
    "email": "Email",
    "e-mail": "Email",
    "event": "Event",
}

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
