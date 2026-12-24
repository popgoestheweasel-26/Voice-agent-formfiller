"""Offline speech-to-text with faster-whisper.

The model is loaded once per process and reused by every session. Transcription runs in
a worker thread behind a semaphore, so one CPU-heavy job runs at a time. With
local_files_only the model is never downloaded at runtime: download it once with
`python -m app.download_models`.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

import numpy as np

from .base import Health, ProviderError

log = logging.getLogger("whisper")

_models: dict[tuple, Any] = {}
_load_lock = threading.Lock()


def _load(model: str, device: str, compute_type: str, root: str, local_only: bool):
    key = (model, device, compute_type, root)
    with _load_lock:
        if key not in _models:
            from faster_whisper import WhisperModel  # imported lazily: heavy

            log.info("loading whisper model %s (%s, %s)", model, device, compute_type)
            _models[key] = WhisperModel(
                model, device=device, compute_type=compute_type,
                download_root=root, local_files_only=local_only,
            )
        return _models[key]


class WhisperLocal:
    name = "whisper-local"
    local = True

    def __init__(self, model: str, device: str, compute_type: str, model_dir: str, language: str | None):
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.model_dir = model_dir
        self.language = language
        self._sem = asyncio.Semaphore(1)

    def _model(self):
        try:
            return _load(self.model_name, self.device, self.compute_type, self.model_dir, True)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(
                f"Whisper model '{self.model_name}' is not available locally. "
                "Run: python -m app.download_models"
            ) from e

    @property
    def loaded(self) -> bool:
        return any(k[0] == self.model_name for k in _models)

    def preload(self) -> None:
        self._model()

    def _run(self, pcm16: bytes) -> str:
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size < 1600:  # < 0.1 s
            return ""
        segments, _info = self._model().transcribe(
            audio,
            language=self.language,
            beam_size=1,                      # greedy: fastest on CPU
            vad_filter=True,                  # Silero VAD strips silence/noise inside the clip
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
        )
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.8]
        return " ".join(p for p in parts if p).strip()

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> str:
        if sample_rate != 16000:
            raise ProviderError("whisper-local expects 16 kHz audio")
        async with self._sem:
            return await asyncio.to_thread(self._run, pcm16)

    async def health(self) -> Health:
        info = {"model": self.model_name, "device": self.device, "loaded": self.loaded}
        if self.loaded:
            return Health(True, "loaded", info)
        try:
            await asyncio.to_thread(self.preload)
            return Health(True, "loaded", {**info, "loaded": True})
        except ProviderError as e:
            return Health(False, str(e), info)
