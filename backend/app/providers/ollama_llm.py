"""Offline LLM via Ollama's local HTTP API (/api/chat with a JSON-schema `format`).

Offline mode refuses any base URL that is not a loopback address, so this provider
cannot be pointed at a remote server by mistake.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import is_loopback_url
from .base import Health, ProviderError


class OllamaLLM:
    name = "ollama"
    local = True

    def __init__(self, base_url: str, model: str, timeout_s: float, keep_alive: str, num_ctx: int,
                 transport: httpx.AsyncBaseTransport | None = None):
        if not is_loopback_url(base_url):
            raise ProviderError(f"OLLAMA_BASE_URL must be a local address in offline mode, got {base_url}")
        self.base_url = base_url
        self.model = model
        self.keep_alive = keep_alive
        self.num_ctx = num_ctx
        # Keep the connection open between turns (httpx drops idle ones after 5 s by default),
        # so a turn does not wait for a new connection.
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport,
                                         limits=httpx.Limits(keepalive_expiry=600))

    async def complete_json(self, system: str, user: str, schema: dict[str, Any], *,
                            num_ctx: int | None = None, num_predict: int = 512,
                            timeout_s: float | None = None) -> str:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,           # constrained decoding to the extraction schema
            "stream": False,
            "think": False,             # thinking models (qwen3, ...) answer directly: no hidden reasoning delay
            "keep_alive": self.keep_alive,  # keep the model loaded between turns
            "options": {"temperature": 0, "num_ctx": num_ctx or self.num_ctx, "num_predict": num_predict},
        }
        try:
            r = await self._client.post("/api/chat", json=body,
                                        **({"timeout": timeout_s} if timeout_s else {}))
        except httpx.HTTPError as e:
            raise ProviderError(f"Ollama is not reachable at {self.base_url}. Is it running? ({e.__class__.__name__})") from e
        if r.status_code == 404:
            raise ProviderError(f"Ollama model '{self.model}' is not installed. Run: ollama pull {self.model}")
        if r.status_code != 200:
            raise ProviderError(f"Ollama error {r.status_code}: {r.text[:200]}")
        try:
            return r.json()["message"]["content"]
        except (ValueError, KeyError) as e:
            raise ProviderError("Ollama returned an unexpected response") from e

    async def health(self) -> Health:
        info = {"base_url": self.base_url, "model": self.model}
        try:
            r = await self._client.get("/api/tags", timeout=3)
            models = [m.get("name", "") for m in r.json().get("models", [])]
        except (httpx.HTTPError, ValueError, json.JSONDecodeError):
            return Health(False, f"Ollama is not running at {self.base_url}", info)
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if wanted not in models:
            return Health(False, f"Model '{self.model}' is not pulled. Run: ollama pull {self.model}", {**info, "installed": models})
        return Health(True, "ready", info)

    async def aclose(self) -> None:
        await self._client.aclose()
