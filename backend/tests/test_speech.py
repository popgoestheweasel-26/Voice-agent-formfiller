"""Speech recognition (real faster-whisper model) and VAD segmentation on real audio.

The Whisper tests run against the locally downloaded model and are skipped if it has
not been downloaded (python -m app.download_models).
"""

from __future__ import annotations

import wave

import numpy as np
import pytest

from app.audio.vad import Segmenter, VadConfig
from app.config import get_settings
from app.providers.base import ProviderError
from app.providers.whisper_local import WhisperLocal
from tests.conftest import FIXTURES

SR = 16000


def load(name: str) -> np.ndarray:
    with wave.open(str(FIXTURES / name), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(SR * seconds), dtype=np.int16)


def noise(n: int, dbfs: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    amp = 32768 * 10 ** (dbfs / 20)
    return np.clip(rng.normal(0, amp, n), -32768, 32767).astype(np.int16)


def mix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.clip(a.astype(np.int32) + b.astype(np.int32), -32768, 32767).astype(np.int16)


def stream(seg: Segmenter, audio: np.ndarray, chunk: int = 640) -> list[tuple[str, bytes]]:
    events = []
    raw = audio.tobytes()
    for i in range(0, len(raw), chunk * 2):
        events += seg.feed(raw[i:i + chunk * 2])
    return events


def utterances(events):
    return [p for k, p in events if k == "utterance"]


# ----------------------------------------------------------------- VAD
def test_vad_silence_produces_nothing():
    assert utterances(stream(Segmenter(), silence(5))) == []


def test_vad_steady_background_noise_is_not_speech():
    assert utterances(stream(Segmenter(), noise(SR * 5, -45))) == []


def test_vad_cuts_one_utterance_from_speech():
    audio = np.concatenate([silence(1), load("clear.wav"), silence(1.5)])
    utts = utterances(stream(Segmenter(), audio))
    assert len(utts) == 1
    assert len(utts[0]) / 2 / SR > 3  # most of the sentence is in it


def test_vad_works_over_background_noise():
    clean = np.concatenate([silence(1), load("clear.wav"), silence(1.5)])
    noisy = mix(clean, noise(len(clean), -40))
    assert len(utterances(stream(Segmenter(), noisy))) >= 1


def test_vad_drops_short_clicks():
    click = noise(int(SR * 0.15), -10)
    events = stream(Segmenter(), np.concatenate([silence(1), click, silence(1.5)]))
    assert utterances(events) == []


def test_vad_long_speech_is_split_at_max_length():
    long = np.concatenate([load("long.wav")] * 2)
    seg = Segmenter(VadConfig(max_utterance_s=8, end_silence_ms=2000))
    utts = utterances(stream(seg, np.concatenate([long, silence(2.5)])))
    assert len(utts) >= 3 and all(len(u) / 2 / SR <= 8.1 for u in utts)


def test_vad_flush_ends_current_utterance():
    seg = Segmenter()
    stream(seg, np.concatenate([silence(0.5), load("clear.wav")[: SR * 2]]))
    assert seg.in_speech
    assert utterances(seg.flush())


# ------------------------------------------------------------- Whisper
@pytest.fixture(scope="module")
def whisper():
    s = get_settings()
    w = WhisperLocal(s.whisper_model, "cpu", "int8", str(s.whisper_model_dir), "en")
    try:
        w.preload()
    except ProviderError:
        pytest.skip("Whisper model not downloaded (python -m app.download_models)")
    return w


def words_of(text: str) -> set[str]:
    return set("".join(c.lower() if c.isalnum() else " " for c in text).split())


async def test_whisper_clear_speech(whisper):
    text = await whisper.transcribe(load("clear.wav").tobytes())
    assert {"call", "abc", "capital", "quarterly", "investment", "review"} <= words_of(text)


async def test_whisper_background_noise(whisper):
    clean = load("clear.wav")
    text = await whisper.transcribe(mix(clean, noise(len(clean), -32)).tobytes())
    assert {"call", "capital", "quarterly", "review"} <= words_of(text)


async def test_whisper_long_multi_sentence_speech(whisper):
    text = await whisper.transcribe(load("long.wav").tobytes())
    w = words_of(text)
    assert {"rahul", "sharma", "pricing", "enterprise", "software", "proposal", "friday", "meeting"} <= w
    assert text.count(".") >= 3  # sentences are kept


async def test_whisper_silence_returns_empty(whisper):
    assert await whisper.transcribe(silence(3).tobytes()) == ""


async def test_whisper_pure_noise_returns_little_or_nothing(whisper):
    text = await whisper.transcribe(noise(SR * 3, -40).tobytes())
    assert len(text.split()) <= 2


def test_vad_adapts_to_noise_that_starts_loud():
    # Loud steady noise from the first frame, then speech on top, then noise only again.
    clean = np.concatenate([silence(2), load("clear.wav"), silence(3)])
    noisy = mix(clean, noise(len(clean), -38, seed=3))
    seg = Segmenter()
    utts = utterances(stream(seg, noisy))
    assert len(utts) >= 1 and not seg.in_speech  # speech found, and the noise did not keep it open


def _end_after_speech(audio: np.ndarray, speech_end_s: float) -> float | None:
    seg = Segmenter(VadConfig())
    pcm = audio.astype(np.int16).tobytes()
    for i in range(0, len(pcm), 1280):
        if any(ev == "utterance" for ev, _ in seg.feed(pcm[i:i + 1280])):
            return (i + 1280) / 2 / 16000 - speech_end_s
    return None


@pytest.mark.parametrize("tail_db", [-45, -40, -35])
def test_turn_ends_when_noise_starts_as_the_user_stops(tail_db):
    # Fan / AC / office noise that begins right after the user stops talking must not keep
    # the turn open (previously the assistant waited for the 30 s limit).
    speech = load("clear.wav")
    audio = np.concatenate([silence(1), speech, noise(16000 * 6, tail_db, seed=3)])
    end = _end_after_speech(audio, 1 + len(speech) / 16000)
    assert end is not None and end < 2.0


def test_turn_ends_after_digital_silence_then_noise():
    # Browser noise suppression outputs near-zero samples between words; that must not
    # drag the noise floor so low that ordinary room noise afterwards looks like speech.
    speech = load("clear.wav")
    audio = np.concatenate([silence(1), speech, silence(0.5), noise(16000 * 6, -45, seed=4)])
    end = _end_after_speech(audio, 1 + len(speech) / 16000)
    assert end is not None and end < 4.0


def test_sentence_pauses_split_but_words_are_never_cut():
    long = load("long.wav")  # 5 sentences separated by ~0.9 s pauses
    events = stream(Segmenter(VadConfig()), np.concatenate([silence(1), long, silence(2)]))
    assert len(utterances(events)) == 5


# ----------------------------------------------------------------- microphone sensitivity
def _soft(gain_db: float) -> np.ndarray:
    quiet = (load("clear.wav") * 10 ** (gain_db / 20)).astype(np.int16)
    clip = np.concatenate([silence(1), quiet, silence(1.5)])
    return mix(clip, noise(len(clip), -68))


@pytest.mark.parametrize("gain_db, heard_at", [
    (0, {"low", "normal", "high"}),        # ordinary speech: every level
    (-28, {"normal", "high"}),             # a softer voice: Low ignores it
    (-36, {"high"}),                       # very soft or far from the microphone: only High
])
def test_mic_sensitivity_sets_how_quiet_a_voice_still_counts(gain_db, heard_at):
    for level in ("low", "normal", "high"):
        seg = Segmenter()
        seg.set_sensitivity(level)
        assert seg.sensitivity == level
        assert bool(utterances(stream(seg, _soft(gain_db)))) == (level in heard_at), (gain_db, level)


@pytest.mark.parametrize("level", ["low", "normal", "high"])
def test_no_sensitivity_takes_steady_room_noise_for_speech(level):
    seg = Segmenter()
    seg.set_sensitivity(level)
    assert utterances(stream(seg, noise(SR * 5, -45))) == []


def test_an_unknown_sensitivity_is_ignored():
    seg = Segmenter()
    seg.set_sensitivity("loudest")
    seg.set_sensitivity(None)
    assert seg.sensitivity == "normal"

