"""Example sync client: reads what happened from the Activity Assistant's event feed.

Use this when your application cannot receive webhooks (e.g. it is behind a firewall). Run it
every minute, from cron / Task Scheduler, or with --follow:

    python pull_example.py --url https://assistant.yourcompany.com --key <API key> [--follow]

Python 3.9+ standard library only. It keeps its position in pull-position.txt, so every event is
handled once and none is skipped, even after a crash: the position is saved only after the
events before it were handled.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def get(url: str, key: str) -> dict:
    req = urllib.request.Request(url, headers={"X-API-Key": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def handle(event: dict) -> None:
    """Replace with your own code: insert into your database, notify someone, ..."""
    d = event["data"]
    if event["type"] == "activity.saved":
        a = d["activity"]
        print(f"#{event['seq']} new activity {a['id']}: {a.get('date')} {a.get('time')} "
              f"{(a.get('fund_client') or {}).get('label', '?')} - {a.get('topic')}")
    elif event["type"] == "meeting.summarized":
        m = d["meeting"]
        actions = (m.get("summary") or {}).get("action_items", [])
        print(f"#{event['seq']} meeting summary ready {m['id']} '{m.get('title')}': {len(actions)} action item(s)")
    else:
        print(f"#{event['seq']} {event['type']}")


def pull_once(base: str, key: str, position_file: Path) -> int:
    after = int(position_file.read_text().strip() or 0) if position_file.exists() else 0
    handled = 0
    while True:
        page = get(f"{base}/api/v1/events?after={after}&limit=100", key)
        for event in page["events"]:
            handle(event)
            after = event["seq"]
            position_file.write_text(str(after))   # saved after each handled event
            handled += 1
        if len(page["events"]) < 100:
            return handled


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="https://assistant.yourcompany.com")
    ap.add_argument("--key", required=True, help="one of the assistant's API_KEYS")
    ap.add_argument("--position", default="pull-position.txt")
    ap.add_argument("--follow", action="store_true", help="keep running, check every --every seconds")
    ap.add_argument("--every", type=float, default=60)
    args = ap.parse_args()
    base = args.url.rstrip("/")
    while True:
        try:
            n = pull_once(base, args.key, Path(args.position))
            if not args.follow:
                print(f"{n} event(s) handled")
                return
        except urllib.error.HTTPError as e:
            print(f"the assistant answered {e.code}: {e.read().decode()[:200]}")
            if e.code in (401, 503) or not args.follow:
                return
        except urllib.error.URLError as e:
            print(f"could not reach the assistant ({e.reason}); trying again later")
            if not args.follow:
                return
        time.sleep(args.every)


if __name__ == "__main__":
    main()
