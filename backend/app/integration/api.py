"""/api/v1: the API for other applications. Every request needs an API key from API_KEYS,
sent as "X-API-Key: <key>" or "Authorization: Bearer <key>". The web screen keeps using /api/...

  GET  /api/v1/health                  status, plus webhook delivery counts
  GET  /api/v1/activities              newest first          GET /api/v1/activities/{id}
  POST /api/v1/activities              save one (multipart, like /api/activities); Idempotency-Key header
  GET  /api/v1/meetings                newest first          GET /api/v1/meetings/{id}
  GET  /api/v1/events?after=N          what happened since event N, oldest first (the sync feed)
  POST /api/v1/webhook/test            send a "ping" to WEBHOOK_URL
  POST /api/v1/webhook/retry           try failed webhook deliveries again
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile

from . import events
from .webhooks import config_problem

MAX_IDEMPOTENCY_KEY = 200


def api_client(request: Request, x_api_key: str | None = Header(None),
               authorization: str | None = Header(None)) -> str:
    """The calling application's name, from its API key; 401 without a valid key."""
    keys: dict[str, str] = request.app.state.settings.api_keys
    if not keys:
        raise HTTPException(503, "The integration API is off: set API_KEYS in backend/.env and restart.")
    given = (x_api_key or "").strip()
    if not given and authorization and authorization.lower().startswith("bearer "):
        given = authorization[7:].strip()
    name = None
    for key, app_name in keys.items():   # compare every key in constant time
        if hmac.compare_digest(given.encode(), key.encode()):
            name = app_name
    if name is None:
        raise HTTPException(401, "missing or invalid API key", headers={"WWW-Authenticate": "Bearer"})
    return name


router = APIRouter(prefix="/api/v1", tags=["integration"], dependencies=[Depends(api_client)])


def _store(request: Request):  # noqa: ANN202
    store = getattr(request.app.state, "integration", None)
    if store is None:
        raise HTTPException(503, "The integration channel is not running")
    return store


@router.get("/health")
def health(request: Request, client: str = Depends(api_client)) -> dict:
    st = request.app.state
    s = st.settings
    webhook: dict = {"enabled": getattr(st, "webhook_sender", None) is not None}
    if s.webhook_url:
        problem = config_problem(s.webhook_url, s.webhook_secret)
        if problem:
            webhook["problem"] = problem
        elif getattr(st, "integration", None) is not None:
            webhook.update(st.integration.delivery_stats())
    return {"ok": True, "client": client, "meetings_recording": len(st.live_meetings),
            "last_event": st.integration.last_seq() if getattr(st, "integration", None) else 0,
            "webhook": webhook}


@router.get("/activities")
def list_activities(request: Request, limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    return request.app.state.db.list_activities(limit)


@router.get("/activities/{activity_id}")
def get_activity(request: Request, activity_id: str) -> dict:
    a = request.app.state.db.get_activity(activity_id)
    if a is None:
        raise HTTPException(404, "activity not found")
    return a


@router.post("/activities")
async def create_activity(request: Request, response: Response, activity: str = Form(...),
                          files: list[UploadFile] = File(default=[]),
                          idempotency_key: str | None = Header(None),
                          client: str = Depends(api_client)) -> dict:
    from ..activities import save_activity

    st = request.app.state
    key = (idempotency_key or "").strip()
    if len(key) > MAX_IDEMPOTENCY_KEY:
        raise HTTPException(422, f"Idempotency-Key is longer than {MAX_IDEMPOTENCY_KEY} characters")
    if not key:
        return await save_activity(st, st.settings, activity, files, source="api", client=client)

    store = _store(request)
    status, previous = store.reserve(client, key)
    if status == "replay":
        response.headers["Idempotent-Replayed"] = "true"
        return previous
    if status == "busy":
        raise HTTPException(409, "a request with this Idempotency-Key is still being handled")
    try:
        result = await save_activity(st, st.settings, activity, files, source="api", client=client)
    except BaseException:
        store.release(client, key)
        raise
    store.finish(client, key, result)
    return result


@router.get("/meetings")
def list_meetings(request: Request, limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    return request.app.state.meetings.list(limit)


@router.get("/meetings/{meeting_id}")
def get_meeting(request: Request, meeting_id: str) -> dict:
    from ..meetings.api import _meeting
    return _meeting(request, meeting_id)


@router.get("/events")
def list_events(request: Request, after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
                types: str = Query("", description="comma-separated, e.g. activity.saved,meeting.summarized")) -> dict:
    wanted = [t.strip() for t in types.split(",") if t.strip()]
    unknown = [t for t in wanted if t not in events.TYPES]
    if unknown:
        raise HTTPException(422, f"unknown event type(s): {', '.join(unknown)}; known: {', '.join(events.TYPES)}")
    found = _store(request).events_after(after, limit, wanted or None)
    return {"events": found, "next_after": found[-1]["seq"] if found else after}


@router.post("/webhook/test", status_code=202)
def webhook_test(request: Request, client: str = Depends(api_client)) -> dict:
    if getattr(request.app.state, "webhook_sender", None) is None:
        s = request.app.state.settings
        raise HTTPException(409, f"Webhooks are off: {config_problem(s.webhook_url, s.webhook_secret)}")
    event = events.publish(events.PING, {"message": "Test from the Activity Assistant", "requested_by": client})
    return {"queued": True, "event_id": event["id"] if event else None}


@router.post("/webhook/retry")
def webhook_retry(request: Request) -> dict:
    return {"requeued": _store(request).requeue_failed()}
