"""Where the app announces what happened. publish() records a numbered event (read by apps from
/api/v1/events) and, if a webhook is set up, queues it for delivery. Does nothing while the
integration channel is off, and never raises: saving an activity must not fail because of it."""

from __future__ import annotations

import logging
from typing import Callable

from .store import IntegrationStore

log = logging.getLogger("integration")

ACTIVITY_SAVED = "activity.saved"
MEETING_SUMMARIZED = "meeting.summarized"
MEETING_SUMMARY_FAILED = "meeting.summary_failed"
PING = "ping"
TYPES = (ACTIVITY_SAVED, MEETING_SUMMARIZED, MEETING_SUMMARY_FAILED)

_store: IntegrationStore | None = None
_deliver = False
_wake: Callable[[], None] | None = None


def configure(store: IntegrationStore | None, deliver: bool = False, wake: Callable[[], None] | None = None) -> None:
    global _store, _deliver, _wake
    _store, _deliver, _wake = store, deliver, wake


def enabled() -> bool:
    return _store is not None


def publish(type_: str, data: dict) -> dict | None:
    if _store is None:
        return None
    try:
        event = _store.add_event(type_, data, deliver=_deliver)
    except Exception:  # noqa: BLE001
        log.exception("could not record the %s event", type_)
        return None
    if _wake:
        _wake()
    return event


def meeting_data(meeting: dict) -> dict:
    """The part of a meeting sent with events: everything but the transcript lines (fetch them
    with GET /api/v1/meetings/{id})."""
    keep = ("id", "title", "created_at", "ended_at", "recorded_s", "status", "end_reason", "error",
            "has_audio", "warnings", "summary")
    out = {k: meeting.get(k) for k in keep}
    out["segment_count"] = len(meeting.get("segments") or [])
    return out
