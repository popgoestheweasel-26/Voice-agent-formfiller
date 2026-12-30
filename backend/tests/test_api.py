"""REST endpoints and the voice WebSocket protocol, with fake providers."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.providers.base import Health, ProviderError
from tests.conftest import FakeLLM, blank


class FakeSpeech:
    name = "fake-speech"
    local = True
    model_name = "fake"

    hints: list = []

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000, hint: str | None = None) -> str:
        FakeSpeech.hints.append(hint)
        return "I had a call with ABC Capital"

    async def health(self) -> Health:
        return Health(True, "ready")


class FakePiper:
    name = "piper"
    local = True

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.spoken: list[str] = []

    async def synthesize(self, text: str) -> bytes:
        if self.fail:
            raise ProviderError("Piper voice 'x' is not downloaded.")
        self.spoken.append(text)
        return b"RIFF....WAVEfmt "


class FakeProviders:
    def __init__(self, llm, piper=None):  # noqa: ANN001
        self.llm = llm
        self._piper = piper or FakePiper()

    def pipeline(self):
        return FakeSpeech(), self.llm

    def piper(self):
        return self._piper

    def tts(self):
        return self._piper

    async def health(self):
        return {"ready": True}


@pytest.fixture
def strict(monkeypatch):
    monkeypatch.setenv("STRICT_VALIDATION", "true")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "up"))
    from app import config
    config.get_settings.cache_clear()
    import importlib
    import app.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        c.app_module = main
        yield c
    config.get_settings.cache_clear()


def test_barge_in_sensitivity_setting(monkeypatch):
    from app.config import get_settings

    try:
        for value, expected in [("low", "low"), (" OFF ", "off"), ("High", "high"), ("loud", "normal"), ("", "normal")]:
            monkeypatch.setenv("BARGE_IN_SENSITIVITY", value)
            get_settings.cache_clear()
            assert get_settings().barge_in_sensitivity == expected
    finally:
        monkeypatch.delenv("BARGE_IN_SENSITIVITY")
        get_settings.cache_clear()


def test_the_screen_gets_the_real_format_list_and_strict_mode_holds_to_it(strict, client):
    formats = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"]
    assert client.get("/api/meta").json()["activity_formats"] == formats
    base = {"fund_client": {"id": "cli-001", "label": "ABC Capital"}, "topic": "Q1", "date": "2026-12-28", "time": "15:00"}
    for fmt in formats:
        r = client.post("/api/activities", data={"activity": json.dumps({**base, "activity_format": fmt})})
        assert r.status_code == 200, (fmt, r.text)
    for old in ("Meeting", "Video Call", "Roadshow"):
        r = client.post("/api/activities", data={"activity": json.dumps({**base, "activity_format": old})})
        assert r.status_code == 422 and "not an available option" in r.text


def test_the_screen_search_matches_as_you_type(client):
    r = client.get("/api/options/clients", params={"q": "mich"}).json()
    assert [o["label"] for o in r] == ["Michael Brown"] and set(r[0]) == {"id", "label", "sublabel"}
    assert len(client.get("/api/options/deals", params={"q": "", "limit": 50}).json()) == 5
    assert client.get("/api/options/nope").status_code == 404
    assert client.get("/api/options/deals", params={"limit": 51}).status_code == 422


def test_meta_and_health(client):
    meta = client.get("/api/meta").json()
    assert meta["strict_validation"] is False and meta["tts_engine"] == "kokoro"   # no input restrictions by default
    assert not {"default_ai_mode", "online_available"} & set(meta)   # no online mode any more
    assert meta["barge_in"] == "normal" and meta["mic_sensitivity"] == "normal"
    h = client.get("/api/providers/health").json()
    assert {"ready", "speech", "llm", "tts"} <= set(h)
    assert (h["speech"]["provider"], h["llm"]["provider"]) == ("whisper-local", "ollama")
    assert h["tts"]["provider"] in ("kokoro", "piper")          # Piper only when Kokoro is not installed


def test_tts_returns_wav_from_piper(client):
    piper = FakePiper()
    client.app.state.providers = FakeProviders(FakeLLM(), piper)
    r = client.post("/api/tts", json={"text": "Which one did you mean?"}, headers={"origin": "http://localhost:5173"})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content.startswith(b"RIFF") and piper.spoken == ["Which one did you mean?"]


def test_tts_validates_input_and_origin(client):
    client.app.state.providers = FakeProviders(FakeLLM())
    assert client.post("/api/tts", json={"text": ""}).status_code == 422
    assert client.post("/api/tts", json={"text": "x" * 1001}).status_code == 422
    assert client.post("/api/tts", json={"text": "hi", "extra": 1}).status_code in (200, 422)
    assert client.post("/api/tts", json={"text": "hi"}, headers={"origin": "http://evil.example"}).status_code == 403


def test_tts_failure_is_reported_not_rerouted(client):
    client.app.state.providers = FakeProviders(FakeLLM(), FakePiper(fail=True))
    r = client.post("/api/tts", json={"text": "hello"})
    assert r.status_code == 503 and "not downloaded" in r.json()["detail"]


def test_save_accepts_any_input_by_default(client):
    anything = {"fund_client": {"id": "free:someone-new", "label": "Someone New"}, "activity_format": "Lunch",
                "companies": [{"id": "free:acme", "label": "Acme"}], "date": "2026-12-24", "time": "15:00"}
    assert client.post("/api/activities", data={"activity": json.dumps(anything)}).status_code == 200
    bare = {"date": "2026-12-24", "time": "15:00"}   # required fields may be left empty
    assert client.post("/api/activities", data={"activity": json.dumps(bare)}).status_code == 200


def test_save_rejects_unknown_options_in_strict_mode(strict, client):
    bad = {"fund_client": {"id": "free:x", "label": "Invented"}, "activity_format": "Call",
           "date": "2026-12-24", "time": "15:00"}
    r = client.post("/api/activities", data={"activity": json.dumps(bad)})
    assert r.status_code == 422
    good = {**bad, "fund_client": {"id": "cli-001", "label": "ABC Capital"}}
    assert client.post("/api/activities", data={"activity": json.dumps(good)}).status_code == 200


def test_websocket_rejects_foreign_origin(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/voice", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_text()


def _drain_until(ws, kind):  # noqa: ANN001
    seen = []
    while True:
        msg = ws.receive_json()
        seen.append(msg)
        if msg["type"] == kind:
            return msg, seen


def test_websocket_text_turn_fills_form(client):
    client.app.state.providers = FakeProviders(FakeLLM(blank(fund_client={"name": "ABC Capital", "qualifier": None})))
    with client.websocket_connect("/ws/voice") as ws:
        ws.send_text(json.dumps({"type": "hello", "form_state": {}, "today": "2026-12-24"}))
        ready, _ = _drain_until(ws, "ready")
        assert ready["local"] is True and ready["llm"]["ok"] is True
        ws.send_text(json.dumps({"type": "text", "text": "I had a call with ABC Capital"}))
        patch_msg, seen = _drain_until(ws, "apply_patch")
        assert patch_msg["patch"]["fund_client"]["id"] == "cli-001"
        assert any(m.get("state") == "processing" for m in seen)
        state = {"fund_client": patch_msg["patch"]["fund_client"], "date": "2026-12-24", "time": "15:00",
                 "activity_format": "Call", "sources": {"fund_client": "voice"}}
        ws.send_text(json.dumps({"type": "patch_result", "request_id": patch_msg["request_id"],
                                 "result": {"applied_keys": ["fund_client"]}, "state": state}))
        reply, _ = _drain_until(ws, "assistant")
        assert "ABC Capital" in reply["text"]


def test_websocket_audio_goes_through_vad_and_speech(client):
    import numpy as np
    from tests.test_speech import load, silence

    client.app.state.providers = FakeProviders(FakeLLM(blank()))
    audio = np.concatenate([silence(0.6), load("clear.wav"), silence(1.2)]).tobytes()
    with client.websocket_connect("/ws/voice") as ws:
        ws.send_text(json.dumps({"type": "hello", "form_state": {}, "today": "2026-12-24"}))
        _drain_until(ws, "ready")
        for i in range(0, len(audio), 1280):
            ws.send_bytes(audio[i:i + 1280])
        t, seen = _drain_until(ws, "user_transcript")
        assert t["text"] == "I had a call with ABC Capital" and t["source"] == "speech"
        assert "Rahul Sharma" in FakeSpeech.hints[-1] and "Fabrikam" in FakeSpeech.hints[-1]  # names to expect
        states = [m["state"] for m in seen if m["type"] == "state"]
        assert "hearing" in states and "transcribing" in states


def _utterance_messages(ws) -> list[dict]:  # noqa: ANN001
    """Messages from one spoken utterance until the session is listening again or answers."""
    seen = []
    while True:
        m = json.loads(ws.receive_text())
        seen.append(m)
        if m["type"] == "user_transcript" or (m["type"] == "state" and m["state"] == "listening"
                                              and any(x.get("state") == "transcribing" for x in seen)):
            return seen


def test_websocket_starts_with_just_hello(client):
    client.app.state.providers = FakeProviders(FakeLLM(blank()))
    with client.websocket_connect("/ws/voice") as ws:
        ws.send_text(json.dumps({"type": "hello", "form_state": {}, "today": "2026-12-24"}))
        first, _ = _drain_until(ws, "assistant")
        assert first["text"] == "Hello."
    with client.websocket_connect("/ws/voice") as ws:            # guided mode: hello, then its first question
        ws.send_text(json.dumps({"type": "hello", "interaction_mode": "guided", "form_state": {}, "today": "2026-12-24"}))
        first, _ = _drain_until(ws, "assistant")
        assert first["text"].startswith("Hello. Who was the activity with")


def test_websocket_mic_sensitivity_comes_from_the_screen(client):
    """A very soft voice (-36 dB) is not speech at Normal; at High it is, set in hello or later."""
    import numpy as np
    from tests.test_speech import load, mix, noise, silence

    client.app.state.providers = FakeProviders(FakeLLM(blank()))
    quiet = (load("clear.wav") * 10 ** (-36 / 20)).astype(np.int16)
    clip = np.concatenate([silence(1), quiet, silence(1.5)])
    audio = mix(clip, noise(len(clip), -68)).tobytes()

    def heard(hello_extra: dict, later: str | None = None) -> bool:
        with client.websocket_connect("/ws/voice") as ws:
            ws.send_text(json.dumps({"type": "hello", "form_state": {}, "today": "2026-12-24", **hello_extra}))
            _drain_until(ws, "assistant")                        # "Hello."
            if later:
                ws.send_text(json.dumps({"type": "mic_sensitivity", "level": later}))
            for i in range(0, len(audio), 1280):
                ws.send_bytes(audio[i:i + 1280])
            ws.send_text(json.dumps({"type": "text", "text": "hello"}))   # then a typed turn ends the check
            _, seen = _drain_until(ws, "assistant")
            return any(m["type"] == "user_transcript" and m.get("source") == "speech" for m in seen)

    assert heard({}) is False                                    # Normal, the default
    assert heard({}, later="high") is True                       # changed on the screen mid-session
    assert heard({"mic_sensitivity": "high"}) is True            # chosen before starting
    assert heard({"mic_sensitivity": "high"}, later="normal") is False


def test_websocket_discards_the_assistants_own_echo_after_an_interruption(client, monkeypatch):
    """FakeSpeech "hears" the end of the assistant's last reply: after a barge-in at that point
    of the reply it is the assistant's own voice and must not become a turn. Without a barge-in,
    or at another point of the reply, the same words are the user's and are kept."""
    import numpy as np
    from tests.test_speech import load, silence

    heard = "Tell me the fund client or company executive."
    async def transcribe(self, pcm16, sample_rate=16000, hint=None):  # noqa: ANN001, ANN202
        return heard
    monkeypatch.setattr(FakeSpeech, "transcribe", transcribe)
    client.app.state.providers = FakeProviders(FakeLLM(blank()))
    audio = np.concatenate([silence(0.6), load("clear.wav"), silence(1.2)]).tobytes()

    def speak(ws):  # noqa: ANN001
        for i in range(0, len(audio), 1280):
            ws.send_bytes(audio[i:i + 1280])
        return _utterance_messages(ws)

    with client.websocket_connect("/ws/voice") as ws:
        ws.send_text(json.dumps({"type": "hello", "form_state": {}, "today": "2026-12-24"}))
        _drain_until(ws, "assistant")                            # "Hello."
        ws.send_text(json.dumps({"type": "text", "text": "hello"}))
        reply, _ = _drain_until(ws, "assistant")
        assert reply["text"].endswith(heard)

        # Interrupted while "...Tell me the fund client or company executive." was playing: echo, ignored.
        ws.send_text(json.dumps({"type": "barge_in", "played_s": 6.8, "total_s": 7.0}))
        seen = speak(ws)
        assert not any(m["type"] == "user_transcript" for m in seen)
        assert not any(m.get("state") == "processing" for m in seen)

        # Interrupted at the very start of the reply: those words had not played yet.
        ws.send_text(json.dumps({"type": "barge_in", "played_s": 0.4, "total_s": 7.0}))
        seen = speak(ws)
        assert any(m["type"] == "user_transcript" for m in seen)
