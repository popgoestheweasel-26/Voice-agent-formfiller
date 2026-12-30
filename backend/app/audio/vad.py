"""Streaming voice-activity detection that cuts the microphone stream into utterances.

Energy-based with an adaptive noise floor: cheap enough to run on every 30 ms frame.
Only completed utterances are passed to speech-to-text, so silence costs nothing.
Inside each utterance faster-whisper's Silero VAD removes the remaining silence.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

SAMPLE_RATE = 16000
FRAME = 480            # 30 ms
BYTES_PER_FRAME = FRAME * 2


@dataclass
class VadConfig:
    start_frames: int = 4          # 120 ms of speech to start an utterance
    end_silence_ms: int = 800      # this much silence ends it
    pre_roll_ms: int = 300         # audio kept from before speech started
    min_speech_ms: int = 300       # shorter bursts (clicks, coughs) are dropped
    max_utterance_s: int = 30      # long monologues are cut here and continue
    min_dbfs: float = -50.0        # absolute floor: quieter is never speech
    snr_db: float = 10.0           # speech must be this far above the noise floor
    floor_window_ms: int = 2000    # noise floor = a low percentile of the last 2 s
    floor_percentile: float = 10.0
    floor_min_dbfs: float = -70.0  # digital silence must not drag the floor down


# Microphone sensitivity: how quiet a voice may be and still count as speech.
#   (absolute floor dBFS, dB above the room's noise, 30 ms frames of speech to start)
SENSITIVITY = {
    "low": (-42.0, 14.0, 5),      # loud rooms, other people talking nearby: only clear, close speech
    "normal": (-50.0, 10.0, 4),
    "high": (-58.0, 6.0, 3),      # soft voice, quiet room or a microphone further away
}


def _dbfs(frame: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(frame.astype(np.float32) / 32768.0)) + 1e-12))
    return 20.0 * np.log10(rms + 1e-12)


@dataclass
class Segmenter:
    cfg: VadConfig = field(default_factory=VadConfig)
    noise_db: float = -60.0
    _calibrated: bool = False
    _recent: deque = field(default_factory=deque)
    _pending: bytes = b""
    _pre: list[bytes] = field(default_factory=list)
    _utt: list[bytes] = field(default_factory=list)
    _in_speech: bool = False
    _speech_run: int = 0
    _silence_run: int = 0
    _speech_frames: int = 0

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    @property
    def sensitivity(self) -> str:
        level = (self.cfg.min_dbfs, self.cfg.snr_db, self.cfg.start_frames)
        return next((k for k, v in SENSITIVITY.items() if v == level), "custom")

    def set_sensitivity(self, level: object) -> None:
        """low | normal | high (anything else is ignored). The learned noise floor is kept."""
        if isinstance(level, str) and level in SENSITIVITY:
            self.cfg.min_dbfs, self.cfg.snr_db, self.cfg.start_frames = SENSITIVITY[level]

    def _is_speech(self, frame: np.ndarray) -> bool:
        db = max(_dbfs(frame), self.cfg.floor_min_dbfs)
        if not self._calibrated:  # the stream starts with background sound: use it as the floor
            self.noise_db, self._calibrated = db, True
        speech = db > self.cfg.min_dbfs and db > self.noise_db + self.cfg.snr_db
        # Noise floor = the quiet end of the last ~2 s. Speech always has short dips between
        # words, so the floor stays low while someone talks; steady noise (fan, AC, office)
        # that starts when the user stops is learned within ~2 s, so the turn still ends.
        # The -70 dBFS clamp stops browser noise suppression / digital silence from pulling
        # the floor so low that ordinary room noise would look like speech.
        self._recent.append(db)
        if len(self._recent) > max(1, self.cfg.floor_window_ms // 30):
            self._recent.popleft()
        if len(self._recent) >= 10:
            self.noise_db = float(np.percentile(self._recent, self.cfg.floor_percentile))
        return speech

    def feed(self, pcm16: bytes) -> list[tuple[str, bytes]]:
        """Feed audio; returns events: ("start", b"") and ("utterance", pcm)."""
        events: list[tuple[str, bytes]] = []
        data = self._pending + pcm16
        n = len(data) // BYTES_PER_FRAME
        self._pending = data[n * BYTES_PER_FRAME:]
        pre_max = self.cfg.pre_roll_ms // 30
        end_frames = max(1, self.cfg.end_silence_ms // 30)
        max_frames = self.cfg.max_utterance_s * 1000 // 30
        for i in range(n):
            raw = data[i * BYTES_PER_FRAME:(i + 1) * BYTES_PER_FRAME]
            speech = self._is_speech(np.frombuffer(raw, dtype=np.int16))
            if not self._in_speech:
                self._pre.append(raw)
                self._pre = self._pre[-(pre_max + self.cfg.start_frames):]
                self._speech_run = self._speech_run + 1 if speech else 0
                if self._speech_run >= self.cfg.start_frames:
                    self._in_speech = True
                    self._utt = list(self._pre)
                    self._pre = []
                    self._speech_frames = self._speech_run
                    self._silence_run = 0
                    events.append(("start", b""))
                continue
            self._utt.append(raw)
            if speech:
                self._speech_frames += 1
                self._silence_run = 0
            else:
                self._silence_run += 1
            if self._silence_run >= end_frames or len(self._utt) >= max_frames:
                events.extend(self._finish())
        return events

    def _finish(self) -> list[tuple[str, bytes]]:
        utt, speech_ms = b"".join(self._utt), self._speech_frames * 30
        self._utt, self._in_speech, self._speech_run, self._silence_run, self._speech_frames = [], False, 0, 0, 0
        if speech_ms < self.cfg.min_speech_ms:
            return [("discarded", b"")]
        return [("utterance", utt)]

    def reset(self) -> None:
        """Forget any partial utterance; keep the learned noise floor."""
        self._pending, self._pre, self._utt = b"", [], []
        self._in_speech, self._speech_run, self._silence_run, self._speech_frames = False, 0, 0, 0

    def flush(self) -> list[tuple[str, bytes]]:
        """End the current utterance now (pause / push-to-talk release)."""
        if self._in_speech:
            return self._finish()
        self._pre = []
        return []
