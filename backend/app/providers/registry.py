"""Builds the local providers once per process and shares them between sessions.

Speech-to-text: faster-whisper.  Understanding: Ollama.  Speech output: Piper.
Everything runs on this computer. A failing provider is reported, never replaced by another.
"""

from __future__ import annotations

from typing import Any

from ..config import Settings
from .ollama_llm import OllamaLLM
from .piper_tts import PiperTTS
from .whisper_local import WhisperLocal


class Providers:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._whisper: WhisperLocal | None = None
        self._ollama: OllamaLLM | None = None
        self._piper: PiperTTS | None = None

    def whisper(self) -> WhisperLocal:
        if self._whisper is None:
            s = self.settings
            self._whisper = WhisperLocal(s.whisper_model, s.whisper_device, s.whisper_compute_type,
                                         str(s.whisper_model_dir), s.whisper_language)
        return self._whisper

    def ollama(self) -> OllamaLLM:
        if self._ollama is None:
            s = self.settings
            self._ollama = OllamaLLM(s.ollama_base_url, s.ollama_model, s.ollama_timeout_s,
                                     s.ollama_keep_alive, s.ollama_num_ctx)
        return self._ollama

    def piper(self) -> PiperTTS:
        if self._piper is None:
            s = self.settings
            self._piper = PiperTTS(s.piper_voice, s.piper_voice_dir, s.piper_length_scale)
        return self._piper

    def pipeline(self) -> tuple[WhisperLocal, OllamaLLM]:
        return self.whisper(), self.ollama()

    async def health(self) -> dict[str, Any]:
        s = self.settings
        w = await self.whisper().health()
        o = await self.ollama().health()
        if s.tts_engine == "piper":
            t = await self.piper().health()
            tts = {"provider": "piper", "ok": t.ok, "detail": t.detail, **t.info}
        else:
            tts = {"provider": "browser", "ok": True, "detail": "on-device browser voice"}
        return {
            "ready": w.ok and o.ok,
            "speech": {"provider": "whisper-local", "ok": w.ok, "detail": w.detail, **w.info},
            "llm": {"provider": "ollama", "ok": o.ok, "detail": o.detail, **o.info},
            "tts": tts,
        }
