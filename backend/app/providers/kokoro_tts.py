"""Offline text-to-speech with Kokoro (https://github.com/thewh1teagle/kokoro-onnx).

Kokoro is a small (82M) neural voice with natural, assistant-like speech; the model is
Apache-2.0 licensed and runs on the CPU with onnxruntime. The model is loaded once per
process and reused; synthesis runs in a worker thread behind a semaphore. The model files are
downloaded once with `python -m app.download_models`; at runtime nothing is fetched.

Voices (KOKORO_VOICE): af_heart (default, warm US female), af_bella, af_nicole, af_sarah,
am_michael, am_fenrir (US male), bf_emma, bf_isabella (UK female), bm_george, bm_lewis (UK male).
"""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import wave
from pathlib import Path
from typing import Any

from .base import Health, ProviderError

log = logging.getLogger("kokoro")

MODEL_FILE = "kokoro-v1.0.int8.onnx"
VOICES_FILE = "voices-v1.0.bin"
DOWNLOAD_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MAX_TTS_CHARS = 1000

_models: dict[str, Any] = {}
_load_lock = threading.Lock()


def language_of(voice: str) -> str:
    """Kokoro voice names start with the accent: a = American English, b = British English."""
    return "en-gb" if voice.startswith("b") else "en-us"


class KokoroTTS:
    name = "kokoro"
    local = True

    def __init__(self, voice: str, model_dir: Path, speed: float = 1.0):
        self.voice = voice
        self.model_dir = Path(model_dir)
        self.speed = speed
        self._sem = asyncio.Semaphore(1)
        self._import_error: str | None = None

    @property
    def model_path(self) -> Path:
        return self.model_dir / MODEL_FILE

    @property
    def voices_path(self) -> Path:
        return self.model_dir / VOICES_FILE

    @property
    def available(self) -> bool:
        """The model files are downloaded."""
        return self.model_path.is_file() and self.voices_path.is_file()

    @property
    def installed(self) -> bool:
        """kokoro-onnx can be imported (checked once)."""
        if self._import_error is None:
            try:
                import kokoro_onnx  # noqa: F401
                self._import_error = ""
            except ImportError as e:
                self._import_error = str(e) or "kokoro-onnx is not installed"
        return self._import_error == ""

    @property
    def usable(self) -> bool:
        return self.available and self.installed

    @property
    def loaded(self) -> bool:
        return str(self.model_path) in _models

    def _load(self):
        key = str(self.model_path)
        with _load_lock:
            if key not in _models:
                if not self.available:
                    raise ProviderError("The Kokoro voice is not downloaded. Run: python -m app.download_models")
                try:
                    from kokoro_onnx import Kokoro  # imported lazily: loads onnxruntime and espeak-ng
                except ImportError as e:
                    raise ProviderError("Kokoro is not installed. Run: pip install kokoro-onnx") from e
                log.info("loading kokoro voice %s", self.voice)
                model = Kokoro(str(self.model_path), str(self.voices_path))
                voices = model.get_voices()
                if self.voice not in voices:
                    raise ProviderError(f"Kokoro has no voice '{self.voice}'. Try one of: "
                                        + ", ".join(v for v in voices if v[:2] in ("af", "am", "bf", "bm")))
                _models[key] = model
            return _models[key]

    def preload(self) -> None:
        self._load().create("Ready.", voice=self.voice, speed=self.speed, lang=language_of(self.voice))

    def _run(self, text: str) -> bytes:
        import numpy as np

        samples, rate = self._load().create(text, voice=self.voice, speed=self.speed, lang=language_of(self.voice))
        pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(rate))
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    async def synthesize(self, text: str) -> bytes:
        """Return a WAV file (16-bit mono) speaking `text`."""
        text = " ".join(text.split())[:MAX_TTS_CHARS]
        if not text:
            raise ProviderError("Nothing to say.")
        async with self._sem:
            try:
                return await asyncio.to_thread(self._run, text)
            except ProviderError:
                raise
            except Exception as e:  # noqa: BLE001
                raise ProviderError(f"Kokoro could not synthesize speech ({type(e).__name__}).") from e

    async def health(self) -> Health:
        info = {"model": self.voice, "loaded": self.loaded}
        if not self.available:
            return Health(False, "the Kokoro voice is not downloaded (python -m app.download_models)", info)
        if not self.installed:
            return Health(False, "kokoro-onnx is not installed (pip install kokoro-onnx)", info)
        return Health(True, "loaded" if self.loaded else "ready", info)
