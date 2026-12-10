#!/usr/bin/env python3
"""
Bulk-creates or updates and publishes all 8 Google-indexed SEO Example Tasks
(+ 32 AI-quotable FAQs) on Apify Store for:
  dominic_the_analyst/nfl-odds-prop-sgp-calculator

Zero external dependencies (Python 3 stdlib only). Costs $0.00 Apify compute
because publishing a task validates against your Actor's existing build without
triggering paid runs.

Usage:
  export APIFY_TOKEN="apify_api_..."
  python3 scripts/publish_apify_seo_tasks.py
  python3 scripts/publish_apify_seo_tasks.py --dry-run
"""

import argparse
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

ACTOR_REF = "dominic_the_analyst~nfl-odds-prop-sgp-calculator"
ACTOR_PUBLIC_BASE = "https://apify.com/dominic_the_analyst/nfl-odds-prop-sgp-calculator/examples"
APIFY_API_BASE = "https://api.apify.com/v2"
USER_AGENT = "DominicTheAnalyst-TaskPublisher/2.1 (+https://apify.com/dominic_the_analyst)"


def api_request(method: str, path: str, token: str, payload: dict | None = None) -> dict:
    url = f"{APIFY_API_BASE}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", USER_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} on {method} {path}: {err_body}") from exc


def load_tasks() -> list[dict]:
    data_path = Path(__file__).resolve().parent.parent / "data" / "apify_seo_tasks.json"
    with open(data_path, "r", encoding="utf-8") as f:
        tasks = json.load(f)
    for t in tasks:
        assert 3 <= len(t["name"]) <= 63, f"Invalid name length: {t['name']}"
        assert 3 <= len(t["title"]) <= 63, f"Invalid title length: {t['title']}"
        assert len(t["description"]) <= 400, f"Description >400 chars: {t['name']}"
        pc = t["publicConfig"]
        assert len(pc["seoTitle"]) <= 60, f"seoTitle >60 chars: {t['name']}"
        assert len(pc["seoDescription"]) <= 160, f"seoDescription >160 chars: {t['name']}"
        for item in pc["faq"]:
            assert len(item["question"]) <= 120, f"FAQ question >120 chars: {t['name']}"
            assert len(item["answer"]) <= 250, f"FAQ answer >250 chars: {t['name']}"
    return tasks


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish 8 SEO tasks to Apify Store.")
    parser.add_argument("--dry-run", action="store_true", help="Validate JSON specs offline.")
    args = parser.parse_args()

    tasks = load_tasks()
    if args.dry_run:
        print(f"[OK] Validated {len(tasks)} Apify SEO task definitions and "
              f"{sum(len(t['publicConfig']['faq']) for t in tasks)} standalone AI FAQs.")
        for t in tasks:
            print(f"  - {ACTOR_PUBLIC_BASE}/{t['name']}  ({len(t['title'])}ch title, "
                  f"{len(t['publicConfig']['seoTitle'])}ch seoTitle)")
        return 0

    token = os.environ.get("APIFY_TOKEN", "").strip()
    if not token:
        print("ERROR: Set APIFY_TOKEN environment variable first.", file=sys.stderr)
        return 1

    actor_info = api_request("GET", f"/acts/{ACTOR_REF}", token)
    act_id = actor_info["data"]["id"]
    username = actor_info["data"].get("username", "dominic_the_analyst")
    print(f"Resolved Actor {ACTOR_REF} -> actId={act_id}")

    existing_resp = api_request("GET", "/actor-tasks?limit=100", token)
    existing_by_name = {
        item["name"]: item["id"]
        for item in existing_resp.get("data", {}).get("items", [])
        if item.get("actId") == act_id or item.get("username") == username
    }

    published_urls = []
    for t in tasks:
        name = t["name"]
        run_options = {"build": "latest", "timeoutSecs": 1200, "memoryMbytes": 2048}
        if name not in existing_by_name:
            created = api_request(
                "POST",
                "/actor-tasks",
                token,
                {
                    "actId": act_id,
                    "name": name,
                    "title": t["title"],
                    "description": t["description"],
                    "options": run_options,
                    "input": t["input"],
                },
            )
            task_id = created["data"]["id"]
            action = "Created"
        else:
            task_id = existing_by_name[name]
            action = "Found existing"

        api_request(
            "PUT",
            f"/actor-tasks/{task_id}",
            token,
            {
                "name": name,
                "title": t["title"],
                "description": t["description"],
                "options": run_options,
                "input": t["input"],
                "isPublic": True,
                "publicConfig": t["publicConfig"],
            },
        )
        landing_url = f"{ACTOR_PUBLIC_BASE}/{name}"
        published_urls.append(landing_url)
        print(f"[{action} + Published] {landing_url}")

    print(f"\nSuccess: {len(published_urls)} Google-indexed SEO task pages are live!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
