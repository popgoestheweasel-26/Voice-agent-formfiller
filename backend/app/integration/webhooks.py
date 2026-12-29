"""Sends events to WEBHOOK_URL: signed, retried, in order of occurrence.

Each request is a POST with the event as JSON:
    {"id": "evt_...", "seq": 12, "type": "activity.saved", "created_at": "...", "data": {...}}
and these headers:
    X-Assistant-Event       the event type
    X-Assistant-Delivery    the event id (the same on every retry: use it to ignore duplicates)
    X-Assistant-Timestamp   unix seconds when this attempt was signed
    X-Assistant-Signature   sha256=<hex HMAC-SHA256 of "<timestamp>.<body>" with WEBHOOK_SECRET>

Any 2xx answer means delivered. Otherwise it is tried again after 10 s, 1 min, 5 min, 30 min,
2 h, then every 6 h, for up to 24 hours; after that it is marked failed (POST /api/v1/webhook/retry
queues failed ones again). Delivery is at least once: a receiver must ignore an event id it has
already handled. Only WEBHOOK_URL is ever contacted, and no event content is written to the logs.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from urllib.parse import urlparse

import httpx

from .store import IntegrationStore

log = logging.getLogger("webhooks")

BACKOFF_S = [10, 60, 300, 1800, 7200, 21600]
GIVE_UP_AFTER_S = 24 * 3600
TIMEOUT_S = 10.0
IDLE_CHECK_S = 5.0
MIN_SECRET_LENGTH = 16


def sign(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def config_problem(url: str, secret: str) -> str | None:
    """Why the webhook settings cannot be used, or None if they are fine."""
    if not url:
        return "WEBHOOK_URL is not set"
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return "WEBHOOK_URL must be an http(s) address"
    if len(secret) < MIN_SECRET_LENGTH:
        return f"WEBHOOK_SECRET must be at least {MIN_SECRET_LENGTH} characters"
    return None


def next_delay(attempts: int) -> float:
    return BACKOFF_S[min(attempts - 1, len(BACKOFF_S) - 1)]


class WebhookSender:
    def __init__(self, store: IntegrationStore, url: str, secret: str):
        self.store, self.url, self.secret = store, url, secret
        self._wake = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        p = urlparse(url)
        if p.scheme == "http" and p.hostname not in ("127.0.0.1", "localhost", "::1"):
            log.warning("WEBHOOK_URL uses http: events travel unencrypted. Use https.")

    def wake(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        async with httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False) as client:
            while True:
                try:
                    await self.deliver_due(client)
                except Exception:  # noqa: BLE001 - keep the sender alive
                    log.exception("webhook delivery round failed")
                try:
                    await asyncio.wait_for(self._wake.wait(), IDLE_CHECK_S)
                except asyncio.TimeoutError:
                    pass
                self._wake.clear()

    async def deliver_due(self, client: httpx.AsyncClient) -> int:
        sent = 0
        for event in self.store.due_deliveries(time.time()):
            attempts = event["attempts"] + 1
            error = await self._send(client, event)
            if error is None:
                self.store.mark_delivered(event["seq"], attempts)
                sent += 1
                continue
            if time.time() - event["first_try"] >= GIVE_UP_AFTER_S:
                self.store.mark_failed(event["seq"], attempts, error)
                log.warning("webhook %s gave up after %d attempts: %s", event["id"], attempts, error)
            else:
                self.store.mark_retry(event["seq"], attempts, time.time() + next_delay(attempts), error)
                log.info("webhook %s attempt %d failed (%s); retrying", event["id"], attempts, error)
        return sent

    async def _send(self, client: httpx.AsyncClient, event: dict) -> str | None:
        body = json.dumps({k: event[k] for k in ("id", "seq", "type", "created_at", "data")}).encode()
        ts = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "ActivityAssistant-Webhook/1",
            "X-Assistant-Event": event["type"],
            "X-Assistant-Delivery": event["id"],
            "X-Assistant-Timestamp": ts,
            "X-Assistant-Signature": sign(self.secret, ts, body),
        }
        try:
            r = await client.post(self.url, content=body, headers=headers)
        except httpx.HTTPError as e:
            return f"{type(e).__name__}: could not reach the receiver"
        if 200 <= r.status_code < 300:
            return None
        return f"receiver answered HTTP {r.status_code}"
