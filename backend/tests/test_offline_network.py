"""The assistant must not contact anything but this computer.

A guard blocks every outbound connection to a non-loopback address for the duration of
each test; any attempt fails the test. The pipeline is then exercised with a local stub
Ollama server, and, if a real Ollama with the configured model is running, with the
real Whisper + Ollama stack end to end.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.assistant.engine import Engine
from app.config import get_settings
from app.providers.base import ProviderError
from app.providers.ollama_llm import OllamaLLM
from app.providers.registry import Providers
from tests.conftest import FakeBrowser, blank

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
attempts: list[str] = []


def _host(address) -> str:  # noqa: ANN001
    return str(address[0] if isinstance(address, tuple) else address)


@pytest.fixture
def no_internet(monkeypatch):
    attempts.clear()
    real_connect = socket.socket.connect
    real_create = socket.create_connection
    real_loop_create = asyncio.BaseEventLoop.create_connection

    def guard(host: str) -> None:
        if host not in LOOPBACK:
            attempts.append(host)
            raise OSError(f"blocked external connection to {host}")

    def connect(self, address):  # noqa: ANN001
        if self.family in (socket.AF_INET, socket.AF_INET6):
            guard(_host(address))
        return real_connect(self, address)

    def create_connection(address, *a, **k):  # noqa: ANN001
        guard(_host(address))
        return real_create(address, *a, **k)

    async def loop_create(self, protocol_factory, host=None, port=None, *a, **k):  # noqa: ANN001
        if host is not None:
            guard(str(host))
        return await real_loop_create(self, protocol_factory, host, port, *a, **k)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", loop_create)
    yield attempts
    assert attempts == [], f"offline mode tried to reach: {attempts}"


class _StubOllama(BaseHTTPRequestHandler):
    reply = blank(fund_client={"name": "ABC Capital", "qualifier": None}, activity_format="Call", time="3 PM")

    def do_GET(self):  # noqa: N802
        self._json({"models": [{"name": "stub-model:latest"}]})

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._json({"message": {"role": "assistant", "content": self.reply}})

    def _json(self, body):  # noqa: ANN001
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):  # noqa: ANN002
        pass


@pytest.fixture
def stub_ollama():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _catalog():
    from app.catalog import Catalog, CatalogOption
    from app.seed import SEED_OPTIONS
    return Catalog(CatalogOption(i, k, l, s, tuple(a)) for i, k, l, s, a in SEED_OPTIONS)


def test_guard_blocks_external_addresses(no_internet):
    with pytest.raises(OSError):
        socket.create_connection(("93.184.216.34", 80), timeout=1)
    no_internet.clear()  # this attempt was the point of the test


def test_offline_ollama_must_be_local():
    with pytest.raises(ProviderError):
        OllamaLLM("http://ollama.example.com:11434", "m", 5, "1m", 2048)


async def test_offline_turn_uses_only_local_services(no_internet, stub_ollama):
    browser = FakeBrowser()
    llm = OllamaLLM(stub_ollama, "stub-model", 10, "1m", 2048)
    eng = Engine(_catalog(), browser, llm, lambda: date(2026, 12, 24))
    out = await eng.handle("I had a call with ABC Capital at 3 PM")
    assert browser.state.fund_client.id == "cli-001" and browser.state.time == "15:00"
    assert "ABC Capital" in out.reply
    assert (await llm.health()).ok


def test_all_providers_are_local():
    p = Providers(get_settings())
    speech, llm = p.pipeline()
    assert speech.local and llm.local and p.piper().local
    assert not hasattr(p, "online") and not hasattr(p, "for_mode")   # no cloud path exists


def test_no_cloud_sdk_is_imported():
    import sys

    import app.main  # noqa: F401
    assert not any(m.startswith(("google.genai", "openai", "anthropic")) for m in sys.modules)


async def test_real_piper_speaks_without_network(no_internet):
    piper = Providers(get_settings()).piper()
    if not piper.available:
        pytest.skip("Piper voice not downloaded")
    wav = await piper.synthesize("I found two clients named Rahul Sharma. Which one did you mean?")
    import io
    import wave
    with wave.open(io.BytesIO(wav)) as w:
        seconds = w.getnframes() / w.getframerate()
        assert w.getnchannels() == 1 and w.getsampwidth() == 2
    assert 2 < seconds < 10


async def test_real_kokoro_speaks_without_network(no_internet):
    kokoro = Providers(get_settings()).kokoro()
    if not kokoro.usable:
        pytest.skip("Kokoro not installed or not downloaded")
    wav = await kokoro.synthesize("I found two clients named Rahul Sharma. Which one did you mean?")
    import io
    import wave
    with wave.open(io.BytesIO(wav)) as w:
        seconds = w.getnframes() / w.getframerate()
        assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 24000
    assert 2 < seconds < 10


async def test_ollama_down_is_reported_not_rerouted(no_internet):
    llm = OllamaLLM("http://127.0.0.1:9", "x", 2, "1m", 2048)  # nothing listens on port 9
    browser = FakeBrowser()
    out = await Engine(_catalog(), browser, llm, lambda: date(2026, 12, 24)).handle("I had a call with ABC Capital")
    assert out.state == "error" and "not reachable" in out.reply
    assert browser.patches == []


# --------------------------------------------- real local stack (if present)
def _real_ollama_ready() -> bool:
    s = get_settings()
    try:
        tags = httpx.get(f"{s.ollama_base_url}/api/tags", timeout=2).json()
    except Exception:  # noqa: BLE001
        return False
    want = s.ollama_model if ":" in s.ollama_model else f"{s.ollama_model}:latest"
    return want in [m["name"] for m in tags.get("models", [])]


@pytest.mark.skipif(not _real_ollama_ready(), reason="Ollama with the configured model is not running")
async def test_real_whisper_and_ollama_pipeline_offline(no_internet):
    from tests.test_speech import load

    s = get_settings()
    p = Providers(s)
    speech, llm = p.pipeline()
    try:
        speech.preload()
    except ProviderError:
        pytest.skip("Whisper model not downloaded")
    text = await speech.transcribe(load("clear.wav").tobytes())
    browser = FakeBrowser()
    eng = Engine(_catalog(), browser, llm, lambda: date(2026, 12, 24))
    out = await eng.handle(text)
    st = browser.state
    assert st.fund_client is not None and st.fund_client.id == "cli-001", (text, out.reply)
    assert st.time == "15:00" and st.date == "2026-12-24"
    assert "quarterly" in st.topic.lower()
    assert browser.saved == []
