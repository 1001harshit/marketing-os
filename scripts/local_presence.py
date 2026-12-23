#!/usr/bin/env python3
"""Google Business Profile and review work for local clients (`scripts/local_presence.py`).

  profile          Check the facts in brand/gbp.json and list what to fix
  review-requests  Build a list of WhatsApp links asking recent customers for a review
  review-replies   Draft replies to unanswered reviews

Nothing here posts or sends. A person taps each WhatsApp link and pastes each reply.
Profile facts and reviews come from the client's own account (manager access or export), not
from the Google Places API, whose terms do not allow storing that content.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import paths  # noqa: E402
from untrusted_data import sanitize_external_text  # noqa: E402
from whatsapp_repurchase import is_opted_in, load_suppressed_phones, normalize_phone  # noqa: E402

GBP = paths.BRAND_DIR / "gbp.json"
OUT = paths.OUTPUTS_DIR / "local"
LISTED_LOG = OUT / "review_requests_log.csv"
REPEAT_DAYS = 180

# field, minimum, what to do
PROFILE_CHECKS = [
    ("primary_category", 1, "Set the most specific primary category."),
    ("additional_categories", 1, "Add every other category that truly applies."),
    ("description", 250, "Write a fuller description (up to 750 characters) covering services and areas."),
    ("services", 5, "List each service, with a short description."),
    ("phone", 1, "Add the main phone number."),
    ("website", 1, "Link the website."),
    ("regular_hours", 1, "Add opening hours."),
    ("holiday_hours_checked", 1, "Set holiday hours."),
    ("photo_count", 20, "Upload real photos until there are at least 20."),
    ("review_count", 20, "Ask every customer for a review until there are at least 20."),
    ("days_since_last_post", 30, "Publish an update at least once a month."),
]


def check_profile(gbp: Dict[str, Any], aeo: Dict[str, Any]) -> List[Dict[str, str]]:
    out = []
    for field, minimum, fix in PROFILE_CHECKS:
        value = gbp.get(field)
        if value is None:
            status = "unknown"
        elif isinstance(value, bool):
            status = "pass" if value else "fail"
        elif field == "days_since_last_post":
            status = "pass" if value <= minimum else "fail"
        elif isinstance(value, (int, float)):
            status = "pass" if value >= minimum else "fail"
        else:
            status = "pass" if len(value) >= minimum else "fail"
        out.append({"check": field, "status": status, "fix": fix})
    for field, clean in (("phone", lambda v: "".join(c for c in v if c.isdigit())[-9:]), ("name", lambda v: " ".join(v.casefold().split()))):
        if gbp.get(field) and aeo.get(field):
            same = clean(gbp[field]) == clean(aeo[field])
            out.append({"check": f"{field} matches brand/aeo.json", "status": "pass" if same else "fail", "fix": f"Use the same {field} everywhere."})
    return out


def read_csv(path: Path, needed: List[str]) -> List[Dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [c for c in needed if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path.name} is missing columns: {', '.join(missing)}")
        return [{k: (v or "").strip() for k, v in r.items() if k} for r in reader]


def plan_requests(rows: List[Dict[str, str]], business: str, link: str, *, calling_code: str, suppressed: set, listed: Dict[str, str], today: date) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Every eligible customer gets the same neutral message. Never filter by how happy they were."""
    ready, skipped, seen = [], [], set()
    for r in rows:
        reason, phone = "", ""
        try:
            phone = normalize_phone(r["phone"], calling_code) or ""
        except ValueError:
            pass
        if not phone:
            reason = "phone number not usable"
        elif not (is_opted_in(r["opted_in"]) and r["opt_in_source"] and r["opt_in_timestamp"]):
            reason = "no recorded WhatsApp consent"
        elif phone in suppressed:
            reason = "opted out"
        elif phone in seen:
            reason = "duplicate"
        elif listed.get(phone, "") > (today - timedelta(days=REPEAT_DAYS)).isoformat():
            reason = f"already asked in the last {REPEAT_DAYS} days"
        if reason:
            skipped.append({"name": r["name"], "reason": reason})
            continue
        seen.add(phone)
        first = r["name"].split()[0] if r["name"] else ""
        msg = f"Hi{' ' + first if first else ''}, thank you for visiting {business}. Would you share your honest feedback in a Google review? It helps other people choose. {link}\n\nReply STOP and we won't message you again."
        ready.append({"name": r["name"], "phone": phone, "message": msg, "link": f"https://wa.me/{phone}?text={quote(msg)}"})
    return ready, skipped


def draft_reply(review: Dict[str, str], business: str) -> Dict[str, str]:
    """Safe starting text. It never confirms the reviewer was a customer or patient, for privacy."""
    try:
        rating = int(float(review["rating"]))
    except ValueError:
        rating = 0
    if rating >= 4:
        text, note = f"Thank you for the kind words. The whole team at {business} appreciates you taking the time to share this.", "Personalize, then post."
    else:
        text, note = f"Thank you for the feedback. We take this seriously and would like to understand what happened. Please contact {business} directly so we can help.", "Owner must read this one before anything is posted."
    return {**review, "text": sanitize_external_text(review["text"])[0], "draft_reply": text, "note": note}


def page(title: str, intro: str, rows: List[str]) -> str:
    return (f"<!DOCTYPE html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>"
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:760px;margin:32px auto;padding:0 20px;color:#17212b}li{margin:0 0 20px}a{color:#0b6e69}p{margin:4px 0}</style>"
            f"<h1>{html.escape(title)}</h1><p>{html.escape(intro)}</p><ol>{''.join(rows)}</ol></html>")


def load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"{path.relative_to(ROOT)} is missing. Copy the matching .example.json and fill it in.")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["profile", "review-requests", "review-replies"])
    ap.add_argument("--file", default="", help="Customers or reviews CSV")
    ap.add_argument("--calling-code", default="", help="Country calling code for local numbers, e.g. 91")
    args = ap.parse_args()
    aeo, gbp = load_json(paths.BRAND_DIR / "aeo.json"), load_json(GBP)
    OUT.mkdir(parents=True, exist_ok=True)

    if args.command == "profile":
        checks = check_profile(gbp, aeo)
        (OUT / "profile_check.json").write_text(json.dumps(checks, indent=2) + "\n", encoding="utf-8")
        for c in checks:
            print(f"{c['status'].upper():8}{c['check']}" + (f": {c['fix']}" if c["status"] != "pass" else ""))
        return 0

    if not args.file:
        raise SystemExit("--file is required")
    if args.command == "review-requests":
        link = gbp.get("review_link") or ""
        if not link.startswith("https://"):
            raise SystemExit("Add review_link to brand/gbp.json (Google Business Profile > Ask for reviews).")
        rows = read_csv(Path(args.file), ["name", "phone", "opted_in", "opt_in_source", "opt_in_timestamp"])
        log = read_csv(LISTED_LOG, ["phone", "listed_on"]) if LISTED_LOG.exists() else []
        listed: Dict[str, str] = {}
        for r in log:
            listed[r["phone"]] = max(r["listed_on"], listed.get(r["phone"], ""))
        code = args.calling_code
        if not code and paths.BRAND_TOKENS_JSON.exists():
            code = str((json.loads(paths.BRAND_TOKENS_JSON.read_text(encoding="utf-8")).get("market") or {}).get("calling_code") or "")
        today = datetime.now(timezone.utc).date()
        ready, skipped = plan_requests(rows, aeo["name"], link, calling_code=code, suppressed=load_suppressed_phones(), listed=listed, today=today)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        out = OUT / f"review_requests_{stamp}.html"
        items = [f"<li><p><strong>{html.escape(r['name'])}</strong> +{r['phone']}</p><p>{html.escape(r['message'])}</p><p><a href='{html.escape(r['link'])}' target='_blank' rel='noopener'>Open in WhatsApp</a></p></li>" for r in ready]
        out.write_text(page("Review requests", "Open each link and press send yourself. If someone replies STOP, record the opt-out.", items), encoding="utf-8")
        fresh = not LISTED_LOG.exists()
        with LISTED_LOG.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if fresh:
                w.writerow(["phone", "listed_on"])
            w.writerows([r["phone"], today.isoformat()] for r in ready)
        print(f"{len(ready)} ready, {len(skipped)} skipped. Open {out.relative_to(ROOT)}")
        for s in skipped:
            print(f"  skipped {s['name'] or '(no name)'}: {s['reason']}")
    else:
        rows = read_csv(Path(args.file), ["author", "rating", "text", "replied"])
        drafts = [draft_reply(r, aeo["name"]) for r in rows if r["replied"].lower() not in {"yes", "true", "1"}]
        items = [f"<li><p><strong>{html.escape(d['author'])}, {html.escape(d['rating'])} stars</strong></p><p>{html.escape(d['text'])}</p><p><em>Draft: {html.escape(d['draft_reply'])}</em></p><p>{html.escape(d['note'])}</p></li>" for d in drafts]
        (OUT / "review_replies.html").write_text(page("Reviews to answer", "Edit each draft so it sounds like the owner, then post it from Google Business Profile.", items), encoding="utf-8")
        (OUT / "review_replies.json").write_text(json.dumps(drafts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{len(drafts)} drafts. Open {(OUT / 'review_replies.html').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
