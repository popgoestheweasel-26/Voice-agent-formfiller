"""The integration channel for other applications: API keys, /api/v1, the event feed, idempotent
saves and webhooks (signed, retried, given up, retried again), plus the two example programs in
deploy/integration, run against the real endpoints."""

from __future__ import annotations

import importlib
import importlib.util
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import parse_api_keys

ROOT = Path(__file__).resolve().parents[2]
KEY = "k_test_" + "a" * 32
OTHER_KEY = "k_test_" + "b" * 32
SECRET = "webhook-secret-for-tests-0123456789"


def load_example(name: str):  # noqa: ANN201
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / "integration" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_client(tmp_path, monkeypatch, **env):  # noqa: ANN001, ANN201
    base = {
        "DATABASE_PATH": str(tmp_path / "activity.db"), "UPLOAD_DIR": str(tmp_path / "uploads"),
        "MEETINGS_DATABASE_PATH": str(tmp_path / "meetings.db"), "MEETINGS_DIR": str(tmp_path / "meetings"),
        "WHISPER_PRELOAD": "false", "PIPER_PRELOAD": "false",
        "API_KEYS": f"crm:{KEY},reports:{OTHER_KEY}", "WEBHOOK_URL": "", "WEBHOOK_SECRET": "",
    }
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    from app import config
    config.get_settings.cache_clear()
    import app.main as main
    importlib.reload(main)
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def _reset_settings():
    yield
    from app import config
    config.get_settings.cache_clear()


def auth(key: str = KEY) -> dict:
    return {"X-API-Key": key}


def activity(**fields) -> dict:
    base = {"fund_client": {"id": "cli-001", "label": "ABC Capital"}, "date": "2026-12-28", "time": "15:00",
            "topic": "Q1 plan", "activity_format": "Call"}
    return {"activity": json.dumps({**base, **fields})}


def wait_for(check, seconds: float = 10.0):  # noqa: ANN001, ANN201
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    return check()


# ------------------------------------------------------------------------------- keys
def test_the_channel_is_off_without_api_keys(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, API_KEYS="") as c:
        r = c.get("/api/v1/health", headers=auth())
        assert r.status_code == 503 and "API_KEYS" in r.json()["detail"]
        assert c.app.state.integration is None
        # the web screen's API is unaffected
        assert c.post("/api/activities", data=activity()).status_code == 200


def test_every_v1_request_needs_a_valid_key(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        for path in ("/api/v1/health", "/api/v1/activities", "/api/v1/meetings", "/api/v1/events"):
            r = c.get(path)
            assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
            assert c.get(path, headers=auth("k_test_" + "z" * 32)).status_code == 401
        assert c.post("/api/v1/activities", data=activity()).status_code == 401
        assert c.get("/api/v1/health", headers=auth()).json()["client"] == "crm"
        assert c.get("/api/v1/health", headers={"Authorization": f"Bearer {OTHER_KEY}"}).json()["client"] == "reports"


def test_short_or_empty_keys_are_ignored():
    keys = parse_api_keys(f" crm:{KEY} , short:abc123, {OTHER_KEY}, :, ")
    assert keys == {KEY: "crm", OTHER_KEY: "app3"}


# ------------------------------------------------------------------------------- feed
def test_saves_from_the_screen_and_from_apps_appear_in_the_event_feed_in_order(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        a = c.post("/api/activities", data=activity(topic="From the screen")).json()
        b = c.post("/api/v1/activities", data=activity(topic="From the CRM"), headers=auth()).json()
        feed = c.get("/api/v1/events", headers=auth()).json()
        assert [e["type"] for e in feed["events"]] == ["activity.saved", "activity.saved"]
        first, second = feed["events"]
        assert first["seq"] < second["seq"] and feed["next_after"] == second["seq"]
        assert (first["data"]["source"], first["data"]["client"]) == ("screen", None)
        assert (second["data"]["source"], second["data"]["client"]) == ("api", "crm")
        assert first["data"]["activity"]["id"] == a["id"] and second["data"]["activity"]["topic"] == "From the CRM"
        # the event carries the same activity the API returns
        assert second["data"]["activity"] == c.get(f"/api/v1/activities/{b['id']}", headers=auth()).json()

        later = c.get(f"/api/v1/events?after={first['seq']}", headers=auth()).json()
        assert [e["id"] for e in later["events"]] == [second["id"]]
        empty = c.get(f"/api/v1/events?after={second['seq']}", headers=auth()).json()
        assert empty == {"events": [], "next_after": second["seq"]}
        assert c.get("/api/v1/events?types=meeting.summarized", headers=auth()).json()["events"] == []
        assert c.get("/api/v1/events?types=bogus", headers=auth()).status_code == 422
        assert c.get("/api/v1/activities/doesnotexist", headers=auth()).status_code == 404


def test_an_idempotency_key_stops_a_retried_save_from_creating_a_second_activity(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch) as c:
        h = {**auth(), "Idempotency-Key": "crm-order-42"}
        r1 = c.post("/api/v1/activities", data=activity(), headers=h)
        r2 = c.post("/api/v1/activities", data=activity(), headers=h)
        assert r1.status_code == r2.status_code == 200
        assert r2.json() == r1.json() and r2.headers.get("idempotent-replayed") == "true"
        assert len(c.get("/api/v1/activities", headers=auth()).json()) == 1
        assert len(c.get("/api/v1/events", headers=auth()).json()["events"]) == 1
        # keys belong to one application: another app may use the same text
        r3 = c.post("/api/v1/activities", data=activity(), headers={**auth(OTHER_KEY), "Idempotency-Key": "crm-order-42"})
        assert r3.json()["id"] != r1.json()["id"]
        # a failed request does not use up its key
        bad = c.post("/api/v1/activities", data={"activity": "{not json"}, headers={**auth(), "Idempotency-Key": "k2"})
        assert bad.status_code == 422
        assert c.post("/api/v1/activities", data=activity(), headers={**auth(), "Idempotency-Key": "k2"}).status_code == 200


# ------------------------------------------------------------------------------- webhooks
class _Receiver:
    """A local HTTP server; plan[i] is the status code for the i-th request (then the last one)."""

    def __init__(self, plan: list[int]):
        self.plan, self.requests = plan, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((dict(self.headers), body))
                code = outer.plan[min(len(outer.requests) - 1, len(outer.plan) - 1)]
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hooks/assistant"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fast_retries(monkeypatch):
    from app.integration import webhooks
    monkeypatch.setattr(webhooks, "BACKOFF_S", [0.2])
    monkeypatch.setattr(webhooks, "IDLE_CHECK_S", 0.1)
    return webhooks


def test_a_saved_activity_is_pushed_to_the_example_receiver_signed_and_verified(tmp_path, monkeypatch):
    example = load_example("receiver_example")
    example.Receiver.secret, example.Receiver.out_dir, example.Receiver.seen = SECRET, tmp_path / "got", set()
    server = ThreadingHTTPServer(("127.0.0.1", 0), example.Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/hooks/assistant"
        with make_client(tmp_path, monkeypatch, WEBHOOK_URL=url, WEBHOOK_SECRET=SECRET) as c:
            saved = c.post("/api/activities", data=activity(topic="Pushed")).json()
            files = wait_for(lambda: list((tmp_path / "got").glob("*.json")))
            assert len(files) == 1, "the receiver accepted nothing (signature rejected?)"
            event = json.loads(files[0].read_text())
            assert event["type"] == "activity.saved" and event["data"]["activity"]["id"] == saved["id"]
            stats = wait_for(lambda: c.get("/api/v1/health", headers=auth()).json()["webhook"].get("delivered"))
            assert stats == 1
    finally:
        server.shutdown()


def test_the_signature_headers_match_what_the_docs_say(tmp_path, monkeypatch):
    example = load_example("receiver_example")
    rx = _Receiver([200])
    try:
        with make_client(tmp_path, monkeypatch, WEBHOOK_URL=rx.url, WEBHOOK_SECRET=SECRET) as c:
            c.post("/api/v1/webhook/test", headers=auth())
            assert wait_for(lambda: rx.requests)
        headers, body = rx.requests[0]
        event = json.loads(body)
        assert event["type"] == "ping" and headers["X-Assistant-Event"] == "ping"
        assert headers["X-Assistant-Delivery"] == event["id"]
        assert example.verify(SECRET, headers["X-Assistant-Timestamp"], body, headers["X-Assistant-Signature"])
        assert not example.verify("wrong-secret-xxxxxxxx", headers["X-Assistant-Timestamp"], body, headers["X-Assistant-Signature"])
        assert not example.verify(SECRET, headers["X-Assistant-Timestamp"], body + b" ", headers["X-Assistant-Signature"])
        old = str(int(headers["X-Assistant-Timestamp"]) - 3600)
        assert not example.verify(SECRET, old, body, headers["X-Assistant-Signature"])
    finally:
        rx.close()


def test_pings_are_not_listed_in_the_feed(tmp_path, monkeypatch):
    rx = _Receiver([200])
    try:
        with make_client(tmp_path, monkeypatch, WEBHOOK_URL=rx.url, WEBHOOK_SECRET=SECRET) as c:
            assert c.post("/api/v1/webhook/test", headers=auth()).status_code == 202
            assert c.get("/api/v1/events", headers=auth()).json()["events"] == []
    finally:
        rx.close()


def test_a_receiver_that_is_down_gets_the_event_once_it_is_back(tmp_path, monkeypatch, fast_retries):
    rx = _Receiver([500, 503, 200])
    try:
        with make_client(tmp_path, monkeypatch, WEBHOOK_URL=rx.url, WEBHOOK_SECRET=SECRET) as c:
            c.post("/api/activities", data=activity())
            hook = wait_for(lambda: (h := c.get("/api/v1/health", headers=auth()).json()["webhook"])["delivered"] and h)
            assert hook["delivered"] == 1 and hook["pending"] == 0 and hook["failed"] == 0
        assert len(rx.requests) == 3
        ids = {h["X-Assistant-Delivery"] for h, _ in rx.requests}
        assert len(ids) == 1, "a retry must carry the same event id"
    finally:
        rx.close()


def test_after_a_day_of_failures_delivery_stops_and_can_be_started_again(tmp_path, monkeypatch, fast_retries):
    monkeypatch.setattr(fast_retries, "GIVE_UP_AFTER_S", 0.5)
    rx = _Receiver([500])
    try:
        with make_client(tmp_path, monkeypatch, WEBHOOK_URL=rx.url, WEBHOOK_SECRET=SECRET) as c:
            c.post("/api/activities", data=activity())
            hook = wait_for(lambda: (h := c.get("/api/v1/health", headers=auth()).json()["webhook"])["failed"] and h)
            assert hook["failed"] == 1 and "HTTP 500" in hook["last_error"]
            rx.plan = [200]
            assert c.post("/api/v1/webhook/retry", headers=auth()).json() == {"requeued": 1}
            assert wait_for(lambda: c.get("/api/v1/health", headers=auth()).json()["webhook"]["delivered"]) == 1
    finally:
        rx.close()


def test_unusable_webhook_settings_are_reported_not_used(tmp_path, monkeypatch):
    with make_client(tmp_path, monkeypatch, WEBHOOK_URL="http://127.0.0.1:9/hooks", WEBHOOK_SECRET="short") as c:
        hook = c.get("/api/v1/health", headers=auth()).json()["webhook"]
        assert hook["enabled"] is False and "WEBHOOK_SECRET" in hook["problem"]
        assert c.post("/api/v1/webhook/test", headers=auth()).status_code == 409
        # the feed still works
        c.post("/api/activities", data=activity())
        assert len(c.get("/api/v1/events", headers=auth()).json()["events"]) == 1


# ------------------------------------------------------------------------------- meetings
def test_meeting_summaries_and_failures_are_announced(tmp_path, monkeypatch):
    import asyncio

    from app.config import get_settings
    from app.integration import events
    from app.integration.store import IntegrationStore
    from app.meetings import recorder
    from app.meetings.store import MeetingStore
    from app.providers.base import ProviderError

    store = MeetingStore(tmp_path / "meetings.db", tmp_path / "meetings")
    feed = IntegrationStore(tmp_path / "activity.db")
    events.configure(feed)
    try:
        mid = store.create("Weekly sync")
        store.add_segment(mid, 0.0, 2.0, "Anita will send the report by Friday.")

        async def fake_summary(*a, **k):
            return {"version": 2, "title": "Weekly sync", "overview": "Report due Friday.", "action_items": [], "warnings": []}
        monkeypatch.setattr(recorder, "summarize", fake_summary)
        asyncio.run(recorder.run_summary(store, None, mid, get_settings()))

        async def broken(*a, **k):
            raise ProviderError("Ollama is not running")
        monkeypatch.setattr(recorder, "summarize", broken)
        asyncio.run(recorder.run_summary(store, None, mid, get_settings()))

        got = feed.events_after(0, 10)
        assert [e["type"] for e in got] == ["meeting.summarized", "meeting.summary_failed"]
        done = got[0]["data"]["meeting"]
        assert done["id"] == mid and done["summary"]["overview"] == "Report due Friday." and done["segment_count"] == 1
        assert "segments" not in done
        assert "Ollama is not running" in got[1]["data"]["meeting"]["error"]
    finally:
        events.configure(None)


# ------------------------------------------------------------------------------- examples, housekeeping
def test_the_pull_example_handles_every_event_once(tmp_path, monkeypatch, capsys):
    pull = load_example("pull_example")
    with make_client(tmp_path, monkeypatch) as c:
        monkeypatch.setattr(pull, "get", lambda url, key: c.get(url.replace("http://assistant", ""), headers=auth(key)).json())
        position = tmp_path / "pos.txt"
        for i in range(3):
            c.post("/api/activities", data=activity(topic=f"T{i}"))
        assert pull.pull_once("http://assistant", KEY, position) == 3
        assert pull.pull_once("http://assistant", KEY, position) == 0
        c.post("/api/activities", data=activity(topic="T3"))
        assert pull.pull_once("http://assistant", KEY, position) == 1
    out = capsys.readouterr().out
    assert [line.split(" - ")[-1] for line in out.strip().splitlines()] == ["T0", "T1", "T2", "T3"]


def test_old_events_are_removed_unless_a_webhook_still_has_to_deliver_them(tmp_path):
    import sqlite3

    from app.integration.store import IntegrationStore

    s = IntegrationStore(tmp_path / "a.db")
    s.add_event("activity.saved", {"n": 1}, deliver=False)
    s.add_event("activity.saved", {"n": 2}, deliver=True)
    with sqlite3.connect(tmp_path / "a.db") as conn:
        conn.execute("UPDATE events SET created_at = '2000-01-01T00:00:00+00:00'")
    assert s.cleanup(30) == 1
    assert [e["data"]["n"] for e in s.events_after(0, 10)] == [2]
    assert s.last_seq() == 2
    s.add_event("activity.saved", {"n": 3}, deliver=False)
    assert s.last_seq() == 3, "numbers are never reused, so an app's position stays valid"
