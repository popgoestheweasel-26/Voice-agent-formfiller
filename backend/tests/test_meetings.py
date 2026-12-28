"""Meeting recorder: reminders, reliability (reconnect, nothing lost or doubled), live
transcription in windows, storage, and the REST API. Summaries: test_meeting_summary.py."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.meetings.recorder import BYTES_PER_SECOND, CONTINUE_PHRASE, Windower, reminder_message
from app.meetings.store import MeetingStore
from app.providers.base import Health, ProviderError
from tests.test_speech import load, mix, noise, silence


def summary_out(**over) -> str:
    base = {"title": "Pipeline review", "overview": "The team reviewed the pipeline.", "outcome": "",
            "topics": [{"title": "Pipeline", "points": ["Rahul will send the deck by Friday."]}],
            "decisions": [], "proposals": [], "action_items": [], "questions": [], "notes": []}
    base.update(over)
    return json.dumps(base)


class FakeSummaryLLM:
    name = "ollama"
    local = True
    model = "fake"

    def __init__(self, ok: bool = True):
        self.calls: list[tuple[str, str, dict]] = []
        self.ok = ok

    async def complete_json(self, system, user, schema, **kw):  # noqa: ANN001
        self.calls.append((system, user, kw))
        if not self.ok:
            raise ProviderError("Ollama is not reachable at http://127.0.0.1:11434. Is it running?")
        return summary_out()

    async def health(self):
        return Health(self.ok, "ready" if self.ok else "Ollama is not running at http://127.0.0.1:11434")


class FakeMeetingSpeech:
    """One line per window. `texts` first, then numbered lines."""
    name = "whisper-local"
    local = True
    model_name = "fake"

    def __init__(self, *texts: str, line: str = "Rahul will send the deck by Friday, point {n}."):
        self.texts = list(texts)
        self.line = line
        self.n = 0
        self.windows: list[float] = []

    async def transcribe_segments(self, pcm16: bytes) -> list[dict]:
        self.n += 1
        self.windows.append(len(pcm16) / BYTES_PER_SECOND)
        text = self.texts.pop(0) if self.texts else self.line.format(n=self.n)
        return [{"start": 0.3, "end": len(pcm16) / BYTES_PER_SECOND - 0.2, "text": text}]

    async def health(self):
        return Health(True, "loaded")


class FakeProviders:
    def __init__(self, speech=None, llm=None):  # noqa: ANN001
        self.speech = speech or FakeMeetingSpeech()
        self.llm = llm or FakeSummaryLLM()

    def whisper(self):
        return self.speech

    def ollama(self):
        return self.llm


# ------------------------------------------------------------- helpers
@pytest.fixture
def make_client(tmp_path, monkeypatch):
    stack = contextlib.ExitStack()

    def make(**env: str) -> TestClient:
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "activity.db"))
        monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "up"))
        monkeypatch.setenv("MEETINGS_DATABASE_PATH", str(tmp_path / "meetings.db"))
        monkeypatch.setenv("MEETINGS_DIR", str(tmp_path / "meetings"))
        monkeypatch.setenv("WHISPER_PRELOAD", "false")
        monkeypatch.setenv("PIPER_PRELOAD", "false")
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        from app import config
        config.get_settings.cache_clear()
        import importlib

        import app.main as main
        importlib.reload(main)
        return stack.enter_context(TestClient(main.app))

    yield make
    stack.close()
    from app import config
    config.get_settings.cache_clear()


def meeting_audio() -> bytes:
    """long.wav: 19 s, five sentences with short pauses."""
    return np.concatenate([silence(0.5), load("long.wav"), silence(1.5)]).tobytes()


def stream(ws, audio: bytes, upto_s: float | None = None, start_s: float = 0.0) -> None:  # noqa: ANN001
    a, b = int(start_s * BYTES_PER_SECOND), len(audio) if upto_s is None else int(upto_s * BYTES_PER_SECOND)
    a -= a % 2
    b -= b % 2
    for i in range(a, b, 1280):
        ws.send_bytes(audio[i:min(i + 1280, b)])


def until(ws, kind: str) -> tuple[dict, list[dict]]:  # noqa: ANN001
    seen = []
    while True:
        m = ws.receive_json()
        seen.append(m)
        if m["type"] == kind:
            return m, seen


def wait_for(fn, timeout: float = 10):  # noqa: ANN001
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if (v := fn()):
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def wait_done(client: TestClient, mid: str, timeout: float = 10) -> dict:
    def done():
        m = client.get(f"/api/meetings/{mid}").json()
        return m if m["status"] not in ("recording", "transcribing", "summarizing") else None
    return wait_for(done, timeout)


def hello(ws, title: str = "", nonce: str = "") -> dict:  # noqa: ANN001
    ws.send_text(json.dumps({"type": "hello", "title": title, "nonce": nonce}))
    started, _ = until(ws, "started")
    return started


# ----------------------------------------------------------- reminders
def test_reminder_text():
    assert reminder_message(900) == "15 minutes have passed. Would you like to continue recording?"
    assert reminder_message(1800).startswith("30 minutes have passed")
    assert reminder_message(3600).startswith("1 hour has passed")
    assert reminder_message(4500).startswith("1 hour 15 minutes have passed")
    assert reminder_message(30).startswith("30 seconds have passed")  # test settings below a minute
    assert reminder_message(7200).startswith("2 hours have passed")


def test_reminders_repeat_and_never_stop_or_pause_the_recording(make_client):
    # A 1.2 s interval stands in for 15 minutes.
    client = make_client(MEETING_REMINDER_MINUTES="0.02")
    providers = FakeProviders()
    client.app.state.providers = providers
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws, "Weekly sync")
        assert started["reminder_s"] == pytest.approx(1.2) and started["max_s"] == 8 * 3600
        first, _ = until(ws, "reminder")                         # nobody answers...
        assert first["n"] == 1 and "Would you like to continue recording?" in first["message"]
        assert first["stops_in_s"] is None
        stream(ws, audio, upto_s=12)                             # ...and the recording goes on
        seg, seen = until(ws, "segment")
        assert not any(m["type"] == "ended" for m in seen)
        second, _ = until(ws, "reminder")                        # the next one comes on time
        assert second["n"] >= 2 and second["elapsed_s"] == pytest.approx(1.2 * second["n"])
        ws.send_text(json.dumps({"type": "continue"}))
        cont, _ = until(ws, "continued")
        assert cont["by"] == "button"
        stream(ws, audio, start_s=12)
        ws.send_text(json.dumps({"type": "stop"}))
        ended, _ = until(ws, "ended")
        assert ended["reason"] == "stopped"
    m = wait_done(client, ended["id"])
    assert m["status"] == "done" and m["end_reason"] == "stopped" and m["title"] == "Weekly sync"
    assert len(m["segments"]) == providers.speech.n >= 2         # every window transcribed, none lost
    assert 20.5 < m["recorded_s"] < 21.5
    assert m["summary"]["version"] == 2 and m["summary"]["topics"]


def test_saying_continue_recording_answers_the_reminder(make_client):
    client = make_client(MEETING_REMINDER_MINUTES="0.01")
    client.app.state.providers = FakeProviders(FakeMeetingSpeech("Yes, continue recording."))
    with client.websocket_connect("/ws/meeting") as ws:
        hello(ws)
        until(ws, "reminder")
        stream(ws, meeting_audio(), upto_s=13)
        cont, seen = until(ws, "continued")
        assert cont["by"] == "voice"
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")


def test_only_the_safety_cap_ends_a_recording_by_itself(make_client):
    client = make_client(MEETING_REMINDER_MINUTES="0.02", MEETING_MAX_MINUTES="0.03")
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        hello(ws, "Board call")
        rem, _ = until(ws, "reminder")
        assert 0 < rem["stops_in_s"] <= 1.2                    # the last reminder says when it stops
        ended, _ = until(ws, "ended")
        assert ended["reason"] == "max_length"
    assert wait_done(client, ended["id"])["title"] == "Board call"


def test_continue_phrases():
    for said in ("Yes, continue recording.", "Keep recording please", "let's keep going with the meeting", "yes continue"):
        assert CONTINUE_PHRASE.search(said), said
    for said in ("Let's continue with item two.", "We should stop here.", "keep it simple"):
        assert not CONTINUE_PHRASE.search(said), said


# --------------------------------------------------------- reliability
def test_a_dropped_connection_resumes_with_nothing_lost_or_doubled(make_client):
    client = make_client()
    providers = FakeProviders()
    client.app.state.providers = providers
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws)
        stream(ws, audio, upto_s=9)
        until(ws, "progress")
    mid, key = started["id"], started["key"]
    m = client.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "recording" and m["live"] is True       # still recording while disconnected
    with client.websocket_connect("/ws/meeting") as ws:
        ws.send_text(json.dumps({"type": "resume", "id": mid, "key": key}))
        resumed, _ = until(ws, "resumed")
        assert resumed["received_bytes"] == 9 * BYTES_PER_SECOND
        stream(ws, audio, start_s=resumed["received_bytes"] / BYTES_PER_SECOND)   # exactly what is missing
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    m = wait_done(client, mid)
    assert m["status"] == "done" and 20.5 < m["recorded_s"] < 21.5
    starts = [s["start_s"] for s in m["segments"]]
    assert starts == sorted(starts) and len(set(s["text"] for s in m["segments"])) == len(m["segments"])
    # The same audio as one uninterrupted recording gives the same windows.
    w, plain = Windower(), []
    for i in range(0, len(audio), 1280):
        plain += w.feed(audio[i:i + 1280])
    plain += w.flush()
    assert len(m["segments"]) == len(plain)
    wav = client.get(f"/api/meetings/{mid}/audio")
    assert wav.status_code == 200 and wav.content[:4] == b"RIFF" and len(wav.content) == 44 + len(audio)


def test_audio_lost_in_a_reconnect_keeps_the_timing(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws)
        stream(ws, audio, upto_s=0.4)                            # silence only before the drop
        until(ws, "progress")
    with client.websocket_connect("/ws/meeting") as ws:
        ws.send_text(json.dumps({"type": "resume", "id": started["id"], "key": started["key"]}))
        until(ws, "resumed")
        ws.send_text(json.dumps({"type": "gap", "bytes": 3 * BYTES_PER_SECOND}))   # 3 s the browser could not keep
        stream(ws, audio, start_s=0.4)
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    m = wait_done(client, started["id"])
    assert 23.5 < m["recorded_s"] < 24.5                         # 21 s of audio + 3 s of silence
    assert m["segments"][0]["start_s"] > 3                       # the speech after the gap is placed after it


def test_a_meeting_whose_browser_never_comes_back_is_still_summarised(make_client):
    client = make_client(MEETING_RESUME_SECONDS="1")
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws)
        stream(ws, meeting_audio(), upto_s=12)
        until(ws, "progress")
    m = wait_done(client, started["id"])
    assert m["status"] == "done" and m["end_reason"] == "disconnected" and len(m["segments"]) >= 1
    with client.websocket_connect("/ws/meeting") as ws:           # too late to resume: told so
        ws.send_text(json.dumps({"type": "resume", "id": started["id"], "key": started["key"]}))
        err, _ = until(ws, "error")
        assert err["code"] == "not_live" and err["recoverable"] is False


def test_resuming_needs_the_meetings_key(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws)
        with client.websocket_connect("/ws/meeting") as other:
            other.send_text(json.dumps({"type": "resume", "id": started["id"], "key": "guessed"}))
            err, _ = until(other, "error")
            assert err["code"] == "not_live"
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")


def test_starting_twice_does_not_create_two_meetings(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        first = hello(ws, nonce="tab-1-start-7")
    with client.websocket_connect("/ws/meeting") as ws:           # the same start, sent again
        again = hello(ws, nonce="tab-1-start-7")
        assert again["id"] == first["id"]
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    assert len(client.get("/api/meetings").json()) == 1


def test_too_many_meetings_at_once_are_refused(make_client):
    client = make_client(MAX_MEETING_SESSIONS="1")
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        hello(ws)
        with client.websocket_connect("/ws/meeting") as other:
            other.send_text(json.dumps({"type": "hello", "title": ""}))
            err, _ = until(other, "error")
            assert "Too many meetings" in err["message"]
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")


def test_meeting_is_recorded_when_ollama_is_down_and_summarised_later(make_client):
    client = make_client()
    providers = FakeProviders(llm=FakeSummaryLLM(ok=False))
    client.app.state.providers = providers
    with client.websocket_connect("/ws/meeting") as ws:
        started = hello(ws)
        assert started["llm"]["ok"] is False
        err, _ = until(ws, "error")
        assert err["recoverable"] and "still recorded" in err["message"]
        stream(ws, meeting_audio())
        ws.send_text(json.dumps({"type": "stop"}))
        ended, _ = until(ws, "ended")
    m = wait_done(client, ended["id"])
    assert m["status"] == "failed" and "transcript is saved" in m["error"] and m["summary"] is None
    assert len(m["segments"]) >= 2
    providers.llm.ok = True
    assert client.post(f"/api/meetings/{ended['id']}/summarize").status_code == 202
    m = wait_done(client, ended["id"])
    assert m["status"] == "done" and m["summary"]["overview"]
    assert client.delete(f"/api/meetings/{ended['id']}").json() == {"ok": True}
    assert client.get(f"/api/meetings/{ended['id']}").status_code == 404


def test_parts_are_summarised_while_the_meeting_is_still_recorded(make_client):
    # A small context makes parts of ~1,500 characters; each window gives a ~240 character line.
    client = make_client(OLLAMA_NUM_CTX="1600")
    line = "We went through the rollout plan for the new billing system, the migration of old invoices, and point {n} on the list."
    providers = FakeProviders(FakeMeetingSpeech(line=line + " " + line))
    client.app.state.providers = providers
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        mid = hello(ws)["id"]
        for _ in range(6):
            stream(ws, audio)
        wait_for(lambda: len(providers.llm.calls) >= 1)          # a finished part, summarised during the meeting
        during = len(providers.llm.calls)
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    m = wait_done(client, mid)
    assert m["status"] == "done" and m["summary"]["parts"] >= 2
    part_calls = [c for c in providers.llm.calls if "Transcript, part" in c[1]]
    assert len(part_calls) == m["summary"]["parts"]              # no part was summarised twice
    assert during >= 1 and all(c[2]["num_ctx"] == 1600 for c in providers.llm.calls)


def test_meeting_rejects_foreign_origin_and_bad_ids(make_client):
    client = make_client()
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/meeting", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_text()
    assert client.get("/api/meetings/..%2F..%2Fx").status_code == 404
    assert client.get("/api/meetings/abc").status_code == 404


def test_meetings_left_mid_way_are_marked_interrupted_on_startup(make_client, tmp_path):
    store = MeetingStore(tmp_path / "meetings.db", tmp_path / "meetings")
    mid = store.create("Crashed")
    store.add_segment(mid, 0, 2, "we got this far")
    store.audio_path(mid, "pcm").write_bytes(b"\x00\x00" * 16000)
    client = make_client()
    m = client.get(f"/api/meetings/{mid}").json()
    assert m["status"] == "interrupted" and m["has_audio"] and m["segments"][0]["text"] == "we got this far"
    assert client.get(f"/api/meetings/{mid}/audio").content[:4] == b"RIFF"


# --------------------------------------------------------------- API
def test_summary_can_be_edited_by_hand(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        mid = hello(ws)["id"]
        stream(ws, meeting_audio())
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    wait_done(client, mid)
    r = client.put(f"/api/meetings/{mid}/summary", json={
        "title": "Edited title", "overview": "Fixed by hand.", "outcome": None,
        "topics": [{"title": "Pipeline", "points": [{"text": "Deck goes out Friday", "lines": [0]}]}],
        "decisions": [], "proposals": [], "questions": [], "notes": [],
        "action_items": [{"task": "Send the deck", "owner": "Rahul", "deadline": "Friday", "status": "Agreed", "lines": []}]})
    assert r.status_code == 200
    m = client.get(f"/api/meetings/{mid}").json()
    assert m["title"] == "Edited title" and m["summary"]["edited"] is True and m["summary"]["overview"] == "Fixed by hand."
    assert client.put(f"/api/meetings/{mid}/summary", json={"overview": "x" * 5000}).status_code == 422


# ------------------------------------------------------------- storage
def test_store_keeps_order_and_refuses_duplicate_lines(tmp_path):
    store = MeetingStore(tmp_path / "meetings.db", tmp_path / "audio")
    mid = store.create("Weekly sync")
    assert store.add_segment(mid, 3, 5, "world") == 0
    assert store.add_segment(mid, 0, 2, "hello") == 1
    assert store.add_segment(mid, 3.2, 5, "world") is None        # the same words at the same time: once
    assert store.add_segment(mid, 60, 62, "world") == 2           # said again later: kept
    assert [s["text"] for s in store.segments(mid)] == ["hello", "world", "world"]
    store.put_part(mid, "k", {"topics": []})
    store.audio_path(mid).write_bytes(b"RIFF")
    assert store.list()[0]["segment_count"] == 3
    assert store.mark_interrupted() == 1 and store.get(mid)["status"] == "interrupted"
    assert store.delete(mid) and store.get(mid) is None and store.get_part(mid, "k") is None
    assert not store.audio_path(mid).exists()
    with pytest.raises(ValueError):
        store.audio_path("../../etc/passwd")


def test_a_database_from_the_earlier_version_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE meetings (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            ended_at TEXT, recorded_s REAL NOT NULL DEFAULT 0, status TEXT NOT NULL, end_reason TEXT, summary TEXT,
            error TEXT, has_audio INTEGER NOT NULL DEFAULT 0);""")
        conn.execute("INSERT INTO meetings (id, created_at, status, summary) VALUES ('abcdef123456', '2026-01-01', 'done', ?)",
                     (json.dumps({"title": "Old", "overview": "o", "key_points": ["k"], "decisions": [], "action_items": [],
                                  "open_questions": []}),))
    m = MeetingStore(path, tmp_path / "audio").get("abcdef123456")
    assert m["summary"]["version"] == 2 and m["summary"]["topics"][0]["points"][0]["text"] == "k" and m["warnings"] == []


# --------------------------------------------------- transcription windows
def test_audio_is_cut_into_windows_at_pauses():
    audio = meeting_audio()
    w, out = Windower(), []
    for i in range(0, len(audio), 1280):
        out += w.feed(audio[i:i + 1280])
    out += w.flush()
    assert len(out) == 2                                     # 5 sentences, 2 Whisper calls
    starts = [s for s, _ in out]
    assert starts == sorted(starts) and 0.2 < starts[0] < 0.6
    assert 10 <= len(out[0][1]) / BYTES_PER_SECOND <= 28
    total = sum(len(p) for _, p in out) / BYTES_PER_SECOND
    assert 17 < total < 21


def test_a_short_remark_followed_by_silence_is_not_held_back():
    audio = np.concatenate([silence(0.5), load("clear.wav"), silence(2.0)]).tobytes()
    w, out = Windower(), []
    for i in range(0, len(audio), 1280):
        out += w.feed(audio[i:i + 1280])
    assert len(out) == 1 and len(out[0][1]) / BYTES_PER_SECOND < 8   # sent after a 1.2 s pause, not at 10 s


def test_talking_without_a_pause_is_cut_at_most_every_28_seconds():
    talk = np.concatenate([load("long.wav")] * 3)                 # ~58 s, only short pauses
    w, out = Windower(), []
    audio = mix(talk, noise(len(talk), -45)).tobytes()
    for i in range(0, len(audio), 1280):
        out += w.feed(audio[i:i + 1280])
    out += w.flush()
    assert all(len(p) / BYTES_PER_SECOND <= 28.1 for _, p in out) and len(out) >= 3


def test_whisper_marks_speech_it_could_not_understand(monkeypatch):
    from app.providers import whisper_local
    from app.providers.whisper_local import WhisperLocal

    class Seg:
        def __init__(self, start, text, logprob=-0.3, compression=1.5, no_speech=0.1):  # noqa: ANN001
            self.start, self.end, self.text = start, start + 2, text
            self.avg_logprob, self.compression_ratio, self.no_speech_prob = logprob, compression, no_speech

    class Model:
        def transcribe(self, audio, **kw):  # noqa: ANN001
            return iter([Seg(0, " We agreed on the budget."), Seg(2, " mumble mumble", logprob=-1.4),
                         Seg(4, " the the the the the the", compression=3.1), Seg(6, " Thank you.", no_speech=0.9),
                         Seg(8, " Next item.")]), None

    w = WhisperLocal("fake", "cpu", "int8", ".", "en")
    monkeypatch.setattr(w, "_model", lambda: Model())
    out = w._run_segments(bytes(32000 * 10))
    assert [s["text"] for s in out] == ["We agreed on the budget.", "[unclear]", "[unclear]", "Next item."]
    assert [s["start"] for s in out] == [0, 2, 4, 8]
    assert whisper_local.UNCLEAR_LOGPROB == -1.0


def test_whisper_lines_after_the_end_of_the_audio_are_dropped(monkeypatch):
    """Seen live at the end of a meeting: '.' lines every 4 s, timed after the clip ended."""
    from app.providers.whisper_local import WhisperLocal

    class Seg:
        def __init__(self, start, end, text):  # noqa: ANN001
            self.start, self.end, self.text = start, end, text
            self.avg_logprob, self.compression_ratio, self.no_speech_prob = -0.4, 1.2, 0.2

    class Model:
        def transcribe(self, audio, **kw):  # noqa: ANN001
            return iter([Seg(0, 4, " Great, that's decided."), Seg(4.2, 6.5, " ..."), Seg(8.5, 12.5, " I'm excited."),
                         Seg(12.5, 16.5, " ."), Seg(16.5, 20.5, " .")]), None

    w = WhisperLocal("fake", "cpu", "int8", ".", "en")
    monkeypatch.setattr(w, "_model", lambda: Model())
    out = w._run_segments(bytes(32000 * 10))         # a 10-second clip
    assert out == [{"start": 0.0, "end": 4.0, "text": "Great, that's decided."},
                   {"start": 8.5, "end": 10.0, "text": "I'm excited."}]


async def test_real_whisper_transcribes_meeting_windows_in_order():
    from app.config import get_settings
    from app.providers.whisper_local import WhisperLocal
    from tests.test_speech import words_of

    s = get_settings()
    whisper = WhisperLocal(s.whisper_model, "cpu", "int8", str(s.whisper_model_dir), "en")
    try:
        whisper.preload()
    except ProviderError:
        pytest.skip("Whisper model not downloaded (python -m app.download_models)")
    clean = np.concatenate([silence(0.5), load("long.wav"), silence(1.5), load("clear.wav"), silence(1.5)])
    audio = mix(clean, noise(len(clean), -40)).tobytes()          # office background noise
    w, windows = Windower(), []
    for i in range(0, len(audio), 1280):
        windows += w.feed(audio[i:i + 1280])
    windows += w.flush()
    lines = []
    for start, pcm in windows:
        lines += [(start + x["start"], x["text"]) for x in await whisper.transcribe_segments(pcm)]
    text = " ".join(t for _, t in lines)
    assert [t for t, _ in lines] == sorted(t for t, _ in lines)                 # chronological
    assert {"rahul", "sharma", "pricing", "proposal", "friday"} <= words_of(text)
    assert {"abc", "capital", "quarterly", "review"} <= words_of(text)          # the next speaker's sentence
    assert lines[-1][0] > 19                                                     # ...placed after the first
    assert len(text.split()) < 140                                               # nothing repeated
    assert await whisper.transcribe_segments(noise(16000 * 5, -40).tobytes()) == []   # noise only: no invented words


# ------------------------------------------------------- server failures
def test_a_line_that_cannot_be_saved_does_not_stop_the_meeting(make_client, monkeypatch):
    client = make_client()
    client.app.state.providers = FakeProviders()
    store = client.app.state.meetings
    real, calls = store.add_segment, {"n": 0}

    def flaky(*a, **kw):  # noqa: ANN002, ANN003
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database or disk is full")
        return real(*a, **kw)

    monkeypatch.setattr(store, "add_segment", flaky)
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        mid = hello(ws)["id"]
        stream(ws, audio)
        ws.send_text(json.dumps({"type": "stop"}))
        _, seen = until(ws, "ended")
    m = wait_done(client, mid)
    assert any(x["type"] == "error" and x["recoverable"] and "disk space" in x["message"] for x in seen)
    assert m["status"] == "done" and len(m["segments"]) == calls["n"] - 1 >= 1   # the rest was saved and summarised
    assert any("could not be transcribed" in w and "disk is full" in w for w in m["summary"]["warnings"])


def test_when_the_audio_file_cannot_be_written_transcription_carries_on(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    audio = meeting_audio()
    with client.websocket_connect("/ws/meeting") as ws:
        mid = hello(ws)["id"]
        stream(ws, audio, upto_s=5)
        live = client.app.state.live_meetings[mid]

        class Full:
            def write(self, _data):  # noqa: ANN001
                raise OSError(28, "No space left on device")

            def close(self):
                pass

        live._audio = Full()
        stream(ws, audio, start_s=5)
        ws.send_text(json.dumps({"type": "stop"}))
        _, seen = until(ws, "ended")
    m = wait_done(client, mid)
    assert any(x["type"] == "error" and x["recoverable"] and "could not save the audio" in x["message"] for x in seen)
    assert m["status"] == "done" and m["segments"] and 20.5 < m["recorded_s"] < 21.5
    assert not m["has_audio"]
    assert any("audio file stopped being saved" in w for w in m["summary"]["warnings"])


def test_a_binary_first_frame_is_refused_without_breaking_the_server(make_client):
    client = make_client()
    client.app.state.providers = FakeProviders()
    with client.websocket_connect("/ws/meeting") as ws:
        ws.send_bytes(b"\x00\x00" * 640)
    with client.websocket_connect("/ws/meeting") as ws:   # the next meeting starts normally
        assert hello(ws)["type"] == "started"
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")


def test_health_says_how_many_meetings_are_recording(make_client):
    """Checked before restarting the service: a restart ends live recordings."""
    client = make_client()
    client.app.state.providers = FakeProviders()
    assert client.get("/api/health").json() == {"ok": True, "meetings_recording": 0}
    with client.websocket_connect("/ws/meeting") as ws:
        hello(ws)
        assert client.get("/api/health").json()["meetings_recording"] == 1
        ws.send_text(json.dumps({"type": "stop"}))
        until(ws, "ended")
    assert client.get("/api/health").json()["meetings_recording"] == 0
