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

UNCLEAR_LOGPROB = -1.0       # Whisper's log_prob_threshold
UNCLEAR_COMPRESSION = 2.4    # Whisper's compression_ratio_threshold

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

    def _run(self, pcm16: bytes, hint: str | None = None) -> str:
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
            initial_prompt=hint or None,      # expected names: improves spelling, costs no time
            no_speech_threshold=0.6,
        )
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.8]
        return " ".join(p for p in parts if p).strip()

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000, hint: str | None = None) -> str:
        if sample_rate != 16000:
            raise ProviderError("whisper-local expects 16 kHz audio")
        async with self._sem:
            return await asyncio.to_thread(self._run, pcm16, hint)

    def _run_segments(self, pcm16: bytes) -> list[dict]:
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size < 1600:
            return []
        segments, _info = self._model().transcribe(
            audio,
            language=self.language,
            beam_size=1,
            vad_filter=True,                  # timestamps stay those of the original audio
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
        )
        duration = audio.size / 16000
        out = []
        for s in segments:
            text = s.text.strip()
            if not text or s.no_speech_prob >= 0.8:
                continue
            # Seen live: after a clip ends, Whisper can go on "hearing" lines (".", "I'm
            # excited.") with times past the end of the audio. Nothing there was said.
            if s.start >= duration - 0.2 or not any(ch.isalnum() for ch in text):
                continue
            # Whisper's own limits for a failed decode: very unsure, or repeating itself (a
            # typical hallucination). Shown as [unclear] instead of possibly invented words.
            if s.avg_logprob < UNCLEAR_LOGPROB or s.compression_ratio > UNCLEAR_COMPRESSION:
                text = "[unclear]"
            out.append({"start": float(s.start), "end": min(float(s.end), duration), "text": text})
        return out

    async def transcribe_segments(self, pcm16: bytes) -> list[dict]:
        """Timed sentences of a longer clip (meeting recordings): [{start, end, text}] in seconds
        from the start of the clip. Uses the same loaded model as `transcribe`."""
        async with self._sem:
            return await asyncio.to_thread(self._run_segments, pcm16)

    async def health(self) -> Health:
        info = {"model": self.model_name, "device": self.device, "loaded": self.loaded}
        if self.loaded:
            return Health(True, "loaded", info)
        try:
            await asyncio.to_thread(self.preload)
            return Health(True, "loaded", {**info, "loaded": True})
        except ProviderError as e:
            return Health(False, str(e), info)
