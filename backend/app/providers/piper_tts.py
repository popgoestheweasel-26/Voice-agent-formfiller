"""Offline text-to-speech with Piper (https://github.com/OHF-Voice/piper1-gpl).

The voice is loaded once per process and reused. Synthesis runs in a worker thread behind
a semaphore. Voices are downloaded once with `python -m app.download_models`; at runtime
nothing is fetched from the internet.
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

log = logging.getLogger("piper")

_voices: dict[str, Any] = {}
_load_lock = threading.Lock()
MAX_TTS_CHARS = 1000


class PiperTTS:
    name = "piper"
    local = True

    def __init__(self, voice: str, voice_dir: Path, length_scale: float = 1.0):
        self.voice = voice
        self.voice_dir = Path(voice_dir)
        self.length_scale = length_scale
        self._sem = asyncio.Semaphore(1)

    @property
    def model_path(self) -> Path:
        return self.voice_dir / f"{self.voice}.onnx"

    @property
    def available(self) -> bool:
        return self.model_path.is_file() and self.model_path.with_suffix(".onnx.json").is_file()

    @property
    def loaded(self) -> bool:
        return str(self.model_path) in _voices

    def _load(self):
        key = str(self.model_path)
        with _load_lock:
            if key not in _voices:
                if not self.available:
                    raise ProviderError(
                        f"Piper voice '{self.voice}' is not downloaded. Run: python -m app.download_models")
                try:
                    from piper_tts import PiperVoice  # imported lazily: loads onnxruntime
                except ImportError as e:
                    raise ProviderError("Piper is not installed. Run: pip install piper-tts") from e
                log.info("loading piper voice %s", self.voice)
                _voices[key] = PiperVoice.load(self.model_path)
            return _voices[key]

    def preload(self) -> None:
        self._load()

    def _run(self, text: str) -> bytes:
        from piper_tts import SynthesisConfig

        voice = self._load()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            voice.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=self.length_scale))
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
                raise ProviderError(f"Piper could not synthesize speech ({type(e).__name__}).") from e

    async def health(self) -> Health:
        info = {"model": self.voice, "loaded": self.loaded}
        if not self.available:
            return Health(False, f"voice '{self.voice}' not downloaded (python -m app.download_models)", info)
        try:
            import piper_tts  # noqa: F401
        except ImportError:
            return Health(False, "piper-tts is not installed (pip install piper-tts)", info)
        return Health(True, "loaded" if self.loaded else "ready", info)
