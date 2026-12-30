"""Which local voice speaks: Kokoro by default, Piper when Kokoro cannot be used."""
from __future__ import annotations

import importlib
import io
import wave

import numpy as np
import pytest

from app.providers import kokoro_tts
from app.providers.base import ProviderError


@pytest.fixture
def settings(tmp_path, monkeypatch):
    def make(**env: str):
        monkeypatch.setenv("KOKORO_MODEL_DIR", str(tmp_path / "kokoro"))
        monkeypatch.setenv("PIPER_VOICE_DIR", str(tmp_path / "piper"))
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        from app import config
        config.get_settings.cache_clear()
        return config.get_settings()
    yield make
    from app import config
    config.get_settings.cache_clear()


def files(folder, *names):  # noqa: ANN001, ANN002
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        (folder / n).write_bytes(b"x")


def test_kokoro_is_the_default_voice_with_af_heart(settings):
    s = settings()
    assert (s.tts_engine, s.kokoro_voice, s.kokoro_speed) == ("kokoro", "af_heart", 1.0)
    assert settings(TTS_ENGINE="loud", KOKORO_SPEED="9").kokoro_speed == 2.0
    assert settings(TTS_ENGINE="loud").tts_engine == "kokoro"


def test_the_voice_used_kokoro_then_piper_then_the_kokoro_error(settings, tmp_path):
    from app.providers.registry import Providers
    s = settings()
    p = Providers(s)
    assert p.tts().name == "kokoro"                              # neither downloaded: Kokoro's error explains
    files(tmp_path / "piper", "en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx.json")
    assert Providers(s).tts().name == "piper"                    # Kokoro missing, Piper there
    files(tmp_path / "kokoro", kokoro_tts.MODEL_FILE, kokoro_tts.VOICES_FILE)
    assert Providers(s).tts().name == ("kokoro" if Providers(s).kokoro().installed else "piper")
    assert Providers(settings(TTS_ENGINE="piper")).tts().name == "piper"
    assert Providers(settings(TTS_ENGINE="browser")).tts() is None


async def test_the_health_check_says_when_piper_stands_in(settings, tmp_path):
    from app.providers.registry import Providers
    files(tmp_path / "piper", "en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx.json")
    p = Providers(settings())
    p.whisper = lambda: _Ok()  # type: ignore[method-assign]
    p.ollama = lambda: _Ok()  # type: ignore[method-assign]
    tts = (await p.health())["tts"]
    assert tts["provider"] == "piper" and "Kokoro is not used: the Kokoro voice is not downloaded" in tts["detail"]


class _Ok:
    async def health(self):  # noqa: ANN201
        from app.providers.base import Health
        return Health(True, "ok", {})


class _FakeModel:
    def __init__(self):
        self.calls = []

    def get_voices(self):  # noqa: ANN201
        return ["af_heart", "bf_emma"]

    def create(self, text, voice, speed, lang):  # noqa: ANN001, ANN201
        self.calls.append((text, voice, speed, lang))
        return np.sin(np.linspace(0, 200, 24000)).astype(np.float32) * 1.5, 24000   # 1 s, clipped


async def test_kokoro_makes_a_16_bit_wav_with_the_voice_accent_and_speed(tmp_path):
    tts = kokoro_tts.KokoroTTS("bf_emma", tmp_path, speed=1.2)
    model = _FakeModel()
    kokoro_tts._models[str(tts.model_path)] = model
    try:
        wav = await tts.synthesize("  Hello   there.  ")
    finally:
        del kokoro_tts._models[str(tts.model_path)]
    assert model.calls == [("Hello there.", "bf_emma", 1.2, "en-gb")]
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, 24000, 24000)
        peak = np.abs(np.frombuffer(w.readframes(24000), dtype="<i2")).max()
    assert peak == 32767                                          # clipped, not wrapped around
    assert kokoro_tts.language_of("af_heart") == "en-us"
    with pytest.raises(ProviderError, match="Nothing to say"):
        await tts.synthesize("   ")


async def test_a_missing_kokoro_voice_says_how_to_get_it(tmp_path):
    tts = kokoro_tts.KokoroTTS("af_heart", tmp_path)
    with pytest.raises(ProviderError, match="python -m app.download_models"):
        await tts.synthesize("Hello")
    assert not (await tts.health()).ok


def test_the_speech_endpoint_speaks_with_kokoro(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "up"))
    monkeypatch.setenv("WHISPER_PRELOAD", "false")
    monkeypatch.setenv("TTS_PRELOAD", "false")
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(tmp_path / "kokoro"))
    files(tmp_path / "kokoro", kokoro_tts.MODEL_FILE, kokoro_tts.VOICES_FILE)
    from app import config
    config.get_settings.cache_clear()
    import app.main as main
    importlib.reload(main)
    with TestClient(main.app) as c:
        voice = main.app.state.providers.kokoro()
        voice._import_error = ""                                  # installed, whatever this machine has
        model = _FakeModel()
        kokoro_tts._models[str(voice.model_path)] = model
        try:
            r = c.post("/api/tts", json={"text": "Which one did you mean?"})
        finally:
            del kokoro_tts._models[str(voice.model_path)]
    config.get_settings.cache_clear()
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content.startswith(b"RIFF")
    assert model.calls == [("Which one did you mean?", "af_heart", 1.0, "en-us")]
