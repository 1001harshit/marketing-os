#!/usr/bin/env python3
"""Customer Review & VOC Harvester (`scripts/harvest_voc.py`).

Extracts customer win points (praise/loved benefits) and pain points
(objections/friction) from local drops in
`brand/inputs/social_and_copy/customer_reviews/` and (when `--live-meta` is
passed with `META_ACCESS_TOKEN` + `META_IG_BUSINESS_ID` in `.env`) recent IG
comments, appending deduplicated quotes into `brand/reviews.md`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from untrusted_data import sanitize_external_text, wrap_untrusted_payload  # noqa: E402
REVIEWS_MD = ROOT / "brand" / "reviews.md"
INPUT_DIR = ROOT / "brand" / "inputs" / "social_and_copy" / "customer_reviews"

WIN_CUES = (
    "amazing", "good", "best", "love", "loved", "great", "super", "result",
    "works", "worked", "worth", "recommend", "favorite", "favourite", "smooth",
    "soft", "gentle", "fast", "quality", "perfect", "happy", "awesome",
)
PAIN_CUES = (
    "expensive", "price", "shipping", "slow", "delay", "small", "smell",
    "allergy", "irritat", "doubt", "skeptic", "didn't", "didnt", "broken",
    "leak", "hard to", "confused", "return", "refund", "worried", "sticky",
)


def _load_env_key(key: str) -> str:
    if os.environ.get(key):
        return os.environ[key]
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == key:
                    val = v.strip().strip('"').strip("'")
                    return "" if val.startswith("your_") else val
    return ""


def _classify_sentiment(text: str) -> str:
    low = text.lower()
    has_pain = any(c in low for c in PAIN_CUES)
    has_win = any(c in low for c in WIN_CUES)
    if has_pain and not has_win:
        return "pain_point"
    if has_win and not has_pain:
        return "win_point"
    if has_pain and has_win:
        return "mixed"
    return "general"


def harvest_local_drops() -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    if not INPUT_DIR.exists():
        return found
    for f in sorted(INPUT_DIR.iterdir()):
        if f.is_file() and f.suffix.lower() in {".txt", ".md", ".csv"} and not f.name.startswith("."):
            for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                txt, flags = sanitize_external_text(line.strip().lstrip("-* "))
                if len(txt) >= 12 and not txt.startswith("#"):
                    found.append({
                        "source": f"drop:{f.name}",
                        "category": _classify_sentiment(txt),
                        "quote": txt,
                        "injection_flags": flags,
                    })
    return found


def harvest_live_meta(limit_posts: int = 12) -> List[Dict[str, str]]:
    token = _load_env_key("META_ACCESS_TOKEN")
    ig_id = _load_env_key("IG_USER_ID") or _load_env_key("META_IG_BUSINESS_ID")
    if not token or not ig_id:
        return []
    from http_client import meta_graph_url, request_with_retry
    url = f"{meta_graph_url()}/{ig_id}/media"
    resp = request_with_retry(
        "GET",
        url,
        params={"fields": "id,caption,timestamp,comments{text,username,timestamp}", "limit": limit_posts, "access_token": token},
        timeout=30,
    )
    if resp.status_code != 200:
        return []
    found: List[Dict[str, str]] = []
    for post in resp.json().get("data", []):
        for c in (post.get("comments") or {}).get("data", []):
            txt, flags = sanitize_external_text((c.get("text") or "").strip())
            cat = _classify_sentiment(txt)
            if len(txt) >= 10 and cat != "general":
                found.append({
                    "source": f"IG:{sanitize_external_text(c.get('username', 'buyer'))[0]}",
                    "category": cat,
                    "quote": txt,
                    "injection_flags": flags,
                })
    return found


def append_deduplicated(quotes: List[Dict[str, str]], dry_run: bool = False) -> Dict[str, Any]:
    existing_text = REVIEWS_MD.read_text(encoding="utf-8") if REVIEWS_MD.exists() else ""
    existing_low = existing_text.lower()
    new_items = []
    for q in quotes:
        clean = " ".join(q["quote"].split())
        if clean.lower() not in existing_low:
            new_items.append({"source": q["source"], "category": q.get("category", "general"), "quote": clean})
            existing_low += "\n" + clean.lower()

    if new_items and not dry_run:
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        block = [f"\n## Harvested Customer Reviews ({today})"]
        for item in new_items:
            block.append(f"- `[{item['category']}]` `{item['source']}`: \"{item['quote']}\"")
        REVIEWS_MD.parent.mkdir(parents=True, exist_ok=True)
        with REVIEWS_MD.open("a", encoding="utf-8") as f:
            f.write("\n".join(block) + "\n")

    inj_count = sum(len(q.get("injection_flags", [])) for q in quotes)
    return wrap_untrusted_payload({
        "ok": True,
        "candidates": len(quotes),
        "new_added": len(new_items),
        "win_points": sum(1 for i in new_items if i["category"] == "win_point"),
        "pain_points": sum(1 for i in new_items if i["category"] == "pain_point"),
        "dry_run": dry_run,
        "items": new_items,
    }, injection_flags_count=inj_count)


def main() -> int:
    parser = argparse.ArgumentParser(description="Harvest customer reviews (win & pain points) into brand/reviews.md")
    parser.add_argument("--live-meta", action="store_true", help="Also pull recent IG comments via META_ACCESS_TOKEN in .env")
    parser.add_argument("--limit-posts", type=int, default=12)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    quotes = harvest_local_drops()
    if args.live_meta:
        quotes.extend(harvest_live_meta(args.limit_posts))
    res = append_deduplicated(quotes, dry_run=args.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
