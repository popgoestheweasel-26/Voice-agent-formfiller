"""Provider interfaces. Speech and LLM providers are swappable; everything after them
(validation, catalog matching, field mapping, saving) is shared and provider-independent.

To add a provider, implement one of these protocols and register it in registry.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """A provider is unavailable or failed. Never triggers a silent fallback."""


@dataclass
class Health:
    ok: bool
    detail: str
    info: dict[str, Any] = field(default_factory=dict)


class SpeechProvider(Protocol):
    name: str
    local: bool

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000, hint: str | None = None) -> str:
        """Transcribe 16-bit mono PCM. Returns "" for silence."""
        ...

    async def health(self) -> Health: ...


class LLMProvider(Protocol):
    name: str
    local: bool

    async def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """Return raw text that should be JSON matching `schema`. Validation is the caller's job."""
        ...

    async def health(self) -> Health: ...


class TTSProvider(Protocol):
    name: str
    local: bool

    async def synthesize(self, text: str) -> bytes:
        """Return a WAV file speaking `text`."""
        ...

    async def health(self) -> Health: ...
