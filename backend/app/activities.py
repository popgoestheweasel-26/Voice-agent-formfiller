"""Saving an activity: one code path for the web screen (/api/activities) and for other
applications (/api/v1/activities), so both get exactly the same checks."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException, UploadFile
from pydantic import ValidationError

from .config import Settings
from .form_spec import MAX_FILE_BYTES, MAX_FILES
from .integration import events
from .notes import sanitize_notes
from .schemas import ActivityCreate, FormSnapshot, Option
from .validation import validate_snapshot


def safe_filename(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" .")
    return name[:120] or "file"


async def save_activity(state: Any, settings: Settings, activity: str, files: list[UploadFile],
                        source: str, client: str | None = None) -> dict:
    """Validates and stores one activity with its files; announces it as activity.saved.
    source: "screen" (the web form, after the user confirmed) or "api" (another application)."""
    try:
        data = ActivityCreate.model_validate(json.loads(activity))
    except (json.JSONDecodeError, ValidationError) as e:
        raise HTTPException(422, f"invalid activity: {e}") from e
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files")

    cat = state.catalog

    def canonical(o: Option | None, kind: str) -> Option | None:
        """Catalog options are replaced by the server's copy; others are kept as given."""
        if o is None:
            return None
        known = cat.get(o.id, kind)
        return known.to_option() if known else Option(id=o.id[:80], label=o.label.strip()[:300], sublabel=o.sublabel)

    snapshot = FormSnapshot(
        fund_client=canonical(data.fund_client, "clients"),
        corporate_access=data.corporate_access,
        deal=canonical(data.deal, "deals"),
        date=data.date,
        time=data.time,
        topic=data.topic.strip(),
        activity_format=data.activity_format.strip(),
        companies=[o for o in (canonical(c, "companies") for c in data.companies) if o],
        research=[o for o in (canonical(r, "research") for r in data.research) if o],
        cc_internal_team=data.cc_internal_team,
        notes_html=sanitize_notes(data.notes_html),
        files=[f.filename or "file" for f in files],
    )
    problems = validate_snapshot(snapshot, cat, settings.strict_validation)
    if problems:
        raise HTTPException(422, {"problems": problems})

    contents: list[tuple[str, bytes]] = []
    for f in files:
        content = await f.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise HTTPException(413, f"{f.filename} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
        contents.append((safe_filename(f.filename or "file"), content))

    payload = snapshot.model_dump(exclude={"sources", "notes_text", "files"})
    names = [name for name, _ in contents]
    saved = state.db.save_activity(payload, data.transcription, names)
    folder = settings.upload_dir / saved["id"]
    for name, content in contents:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)

    events.publish(events.ACTIVITY_SAVED, {
        "activity": {"id": saved["id"], "created_at": saved["created_at"], **payload, "files": names},
        "source": source,
        "client": client,
    })
    if (sender := getattr(state, "crm", None)) is not None:
        sender.enqueue(saved["id"])     # sent to the company CRM in the background (integration/crm.py)
    return {"ok": True, **saved, "files": names}
