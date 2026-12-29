"""Example webhook receiver: the Activity Assistant POSTs events here.

Copy the logic into your own application, or run it as is to watch events arrive:

    python receiver_example.py --port 9000 --secret "<the same WEBHOOK_SECRET as the assistant>"

and set WEBHOOK_URL=http://<this machine>:9000/hooks/assistant in the assistant's backend/.env.
Python 3.9+ standard library only. What a real receiver must do (all shown below):
  1. check the signature, so only the assistant can send events;
  2. refuse old timestamps, so a recorded request cannot be replayed later;
  3. ignore an event id it has already handled (the assistant retries until it gets a 2xx);
  4. answer 2xx quickly, then do the slow work (here: save the event to a file).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_AGE_S = 300          # accept signatures made in the last 5 minutes
MAX_BODY = 5 * 1024 * 1024


def verify(secret: str, timestamp: str, body: bytes, signature: str, now: float | None = None) -> bool:
    """True if the request really comes from the assistant and is recent."""
    try:
        age = abs((now if now is not None else time.time()) - int(timestamp))
    except ValueError:
        return False
    if age > MAX_AGE_S:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


class Receiver(BaseHTTPRequestHandler):
    secret = ""
    out_dir = Path("received-events")
    seen: set[str] = set()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/hooks/assistant":
            return self._answer(404, "not found")
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._answer(413, "too large")
        body = self.rfile.read(length)
        if not verify(self.secret, self.headers.get("X-Assistant-Timestamp", ""), body,
                      self.headers.get("X-Assistant-Signature", "")):
            return self._answer(401, "bad signature")
        event = json.loads(body)
        if event["id"] in self.seen:                       # a retry of something already handled
            return self._answer(200, "duplicate ignored")
        self.seen.add(event["id"])
        self.out_dir.mkdir(exist_ok=True)
        (self.out_dir / f"{event['seq']:08d}-{event['type']}.json").write_text(json.dumps(event, indent=2), encoding="utf-8")
        print(f"#{event['seq']} {event['type']}: {describe(event)}", flush=True)
        self._answer(200, "ok")

    def _answer(self, code: int, text: str) -> None:
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # quiet
        pass


def describe(event: dict) -> str:
    d = event.get("data", {})
    if event["type"] == "activity.saved":
        a = d["activity"]
        who = (a.get("fund_client") or {}).get("label", "?")
        return f"{a['id']} {a.get('date')} {a.get('time')} {who} - {a.get('topic')} (from {d.get('source')})"
    if event["type"].startswith("meeting."):
        m = d["meeting"]
        return f"{m['id']} '{m.get('title')}' status={m.get('status')}"
    return json.dumps(d)[:120]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=9000)
    ap.add_argument("--secret", required=True)
    ap.add_argument("--out", default="received-events")
    args = ap.parse_args()
    Receiver.secret, Receiver.out_dir = args.secret, Path(args.out)
    print(f"Listening on http://{args.host}:{args.port}/hooks/assistant  (events saved in {args.out}/)")
    ThreadingHTTPServer((args.host, args.port), Receiver).serve_forever()


if __name__ == "__main__":
    main()
