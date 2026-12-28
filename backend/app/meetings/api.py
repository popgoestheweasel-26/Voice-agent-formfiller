"""REST endpoints and the WebSocket for the meeting recorder (mounted by app.main)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket
from fastapi.responses import FileResponse

from .recorder import meeting_socket, run_summary
from .store import ACTIVE, MEETING_ID
from .summarize import EditedSummary, apply_edit

router = APIRouter()


def _state(request: Request):  # noqa: ANN202
    return request.app.state


def _meeting(request: Request, meeting_id: str) -> dict:
    if not MEETING_ID.match(meeting_id):
        raise HTTPException(404, "meeting not found")
    m = _state(request).meetings.get(meeting_id)
    if m is None:
        raise HTTPException(404, "meeting not found")
    return m


@router.get("/api/meetings")
def list_meetings(request: Request, limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    return _state(request).meetings.list(limit)


@router.get("/api/meetings/{meeting_id}")
def get_meeting(request: Request, meeting_id: str) -> dict:
    m = _meeting(request, meeting_id)
    st = _state(request)
    job = st.meeting_jobs.get(meeting_id)
    m["pending"] = job.pending if job else 0
    m["live"] = meeting_id in st.live_meetings
    return m


@router.post("/api/meetings/{meeting_id}/summarize", status_code=202)
async def summarize_again(request: Request, meeting_id: str) -> dict:
    """Write (or rewrite) the summary from the saved transcript, e.g. after Ollama was down.
    Parts already summarised are reused, so a retry only does what is left."""
    m = _meeting(request, meeting_id)
    if m["status"] in ACTIVE:
        raise HTTPException(409, f"this meeting is still {m['status']}")
    if not m["segments"]:
        raise HTTPException(409, "this meeting has no transcript to summarise")
    st = _state(request)
    st.meetings.update(meeting_id, status="summarizing", error=None)
    task = asyncio.create_task(run_summary(st.meetings, st.providers.ollama(), meeting_id, st.settings))
    st.summary_tasks.add(task)  # keep a reference until it finishes
    task.add_done_callback(st.summary_tasks.discard)
    return {"ok": True, "status": "summarizing"}


@router.put("/api/meetings/{meeting_id}/summary")
def edit_summary(request: Request, meeting_id: str, edit: EditedSummary) -> dict:
    """Save a summary corrected by hand. It is kept as typed and marked as edited."""
    m = _meeting(request, meeting_id)
    if m["status"] in ACTIVE:
        raise HTTPException(409, f"this meeting is still {m['status']}")
    if m["summary"] is None:
        raise HTTPException(409, "this meeting has no summary yet")
    summary = apply_edit(m["summary"], edit)
    fields = {"summary": summary}
    if edit.title.strip():
        fields["title"] = edit.title.strip()[:200]
    _state(request).meetings.update(meeting_id, **fields)
    return {"ok": True, "summary": summary}


@router.delete("/api/meetings/{meeting_id}")
def delete_meeting(request: Request, meeting_id: str) -> dict:
    m = _meeting(request, meeting_id)
    if m["status"] in ACTIVE:
        raise HTTPException(409, f"this meeting is still {m['status']}")
    _state(request).meetings.delete(meeting_id)
    return {"ok": True}


@router.get("/api/meetings/{meeting_id}/audio")
def meeting_audio(request: Request, meeting_id: str) -> FileResponse:
    _meeting(request, meeting_id)
    path = _state(request).meetings.audio_path(meeting_id)
    if not path.exists():
        raise HTTPException(404, "no audio was kept for this meeting")
    return FileResponse(path, media_type="audio/wav", filename=f"meeting-{meeting_id}.wav")


@router.websocket("/ws/meeting")
async def meeting_ws(ws: WebSocket) -> None:
    st = ws.app.state
    origin = ws.headers.get("origin")
    if origin and origin not in st.settings.allowed_origins:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        await meeting_socket(ws, st)
    finally:
        try:
            await ws.close()
        except RuntimeError:
            pass
