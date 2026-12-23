#!/usr/bin/env python3
"""Stage, preview, draft, and publish Instagram & Facebook organic posts safely.

Hardened Round-2 Guarantees:
- #2: Chat-native single-item approval (`--post-id <ID> --content-hash <HASH>` + 30-min TTL).
- #5: Full IANA timezone support via `zoneinfo.ZoneInfo` (fails loudly on unknown timezone — never silently
      falls back to UTC); saves `fb_post_id` & `ig_post_id` per platform immediately; schedules FB natively
      and queues IG (`IG_QUEUED_FOR_SCHEDULED_TIME`) on mixed `IG+FB` future posts.
- #12: Writes `FAILED` + exact error string to `outputs/social_schedule_queue.csv` on any failure.
- New #C: Uses `upload_file_bytes` so retries never transmit empty file handles.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from compliance_check import assert_copy_compliant, assert_not_placeholder  # noqa: E402
from http_client import AmbiguousDeliveryError, meta_graph_url, request_with_retry, upload_file_bytes  # noqa: E402
from approval_record import APPROVAL_FIELDS, record_approval, require_recorded_approval  # noqa: E402
from human_gate import compute_content_hash, require_single_item_approval  # noqa: E402
import paths as studio_paths  # noqa: E402

QUEUE_CSV = str(studio_paths.SOCIAL_QUEUE_CSV)
PREVIEW_HTML = str(studio_paths.SOCIAL_PREVIEW_HTML)

QUEUE_HEADERS = [
    "post_id", "created_at", "scheduled_time", "sku_id", "platforms",
    "media_type", "local_media_path", "public_media_url", "caption",
    "content_hash", "approval_status", "fb_review_mode",
    "fb_post_id", "ig_post_id", "meta_post_ids", "preview_notes",
    *APPROVAL_FIELDS,
]

LEGACY_TZ_ALIASES = {
    "UTC": "UTC",
    "GMT": "UTC",
    "IST": "Asia/Kolkata",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
}


def load_env(path: str = ".env") -> Dict[str, str]:
    env: Dict[str, str] = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    k, v = s.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def resolve_brand_timezone(env: Optional[Dict[str, str]] = None) -> str:
    """Resolve explicit IANA timezone from brand_tokens.json -> .env. Never silently defaults if invalid."""
    e = env if env is not None else load_env()
    tokens: Dict[str, Any] = {}
    if studio_paths.BRAND_TOKENS_JSON.exists():
        try:
            tokens = json.loads(studio_paths.BRAND_TOKENS_JSON.read_text(encoding="utf-8"))
        except Exception:
            pass
    tz = (
        str((tokens.get("market") or {}).get("timezone") or "").strip()
        or str(e.get("BRAND_TIMEZONE") or os.environ.get("BRAND_TIMEZONE") or "").strip()
    )
    return tz


def resolve_zoneinfo(tz_name: str) -> ZoneInfo:
    """Resolve an IANA zone (e.g. 'Asia/Kolkata') or known short alias; fail loudly on unknown zones."""
    cleaned = (tz_name or "").strip()
    if not cleaned:
        raise ValueError(
            "Timezone is required for scheduling (no silent UTC fallback). "
            "Set market.timezone in brand/brand_tokens.json (e.g. 'Asia/Kolkata' or 'America/New_York') or BRAND_TIMEZONE in .env."
        )
    mapped = LEGACY_TZ_ALIASES.get(cleaned.upper(), cleaned)
    try:
        return ZoneInfo(mapped)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown timezone '{tz_name}'. Use a valid IANA timezone like 'Asia/Kolkata' or 'America/New_York'.") from exc


def parse_schedule_to_unix(schedule_str: str, default_tz_name: str = "") -> Optional[int]:
    """Parse ISO-8601 or 'YYYY-MM-DD HH:MM [IANA_TZ|UTC|IST]' into Unix timestamp; fails loudly on invalid input or unknown zone."""
    raw = (schedule_str or "").strip()
    if not raw or raw.lower().startswith("immediate"):
        return None

    # 1. ISO-8601 with explicit offset or Z
    if "T" in raw:
        try:
            dt_iso = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt_iso.tzinfo is None:
                dt_iso = dt_iso.replace(tzinfo=resolve_zoneinfo(default_tz_name))
            return int(dt_iso.timestamp())
        except ValueError:
            pass

    # 2. 'YYYY-MM-DD HH:MM [Asia/Kolkata | UTC | IST | +05:30]'
    m = re.match(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})(?::\d{2})?(?:\s+([A-Za-z0-9_/+:\-]+))?$", raw)
    if m:
        dt_part, tz_part = m.group(1), (m.group(2) or default_tz_name or "").strip()
        base_dt = datetime.strptime(dt_part, "%Y-%m-%d %H:%M")
        if re.match(r"^[+\-]\d{2}:?\d{2}$", tz_part):
            iso_off = tz_part if ":" in tz_part else f"{tz_part[:3]}:{tz_part[3:]}"
            dt_off = datetime.fromisoformat(f"{dt_part.replace(' ', 'T')}:00{iso_off}")
            return int(dt_off.timestamp())
        tz_obj = resolve_zoneinfo(tz_part)
        return int(base_dt.replace(tzinfo=tz_obj).timestamp())

    raise ValueError(
        f"Could not parse schedule time '{schedule_str}'. Use 'YYYY-MM-DD HH:MM Asia/Kolkata' or ISO-8601 'YYYY-MM-DDTHH:MM:SS+05:30'."
    )


def ensure_queue_csv(queue_csv: str = QUEUE_CSV) -> None:
    os.makedirs(os.path.dirname(queue_csv) or ".", exist_ok=True)
    if not os.path.exists(queue_csv):
        with open(queue_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(QUEUE_HEADERS)


def read_queue(queue_csv: str = QUEUE_CSV) -> List[Dict[str, str]]:
    ensure_queue_csv(queue_csv)
    with open(queue_csv, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if "scheduled_time" not in r and "scheduled_time_ist" in r:
            r["scheduled_time"] = r.get("scheduled_time_ist", "")
    return rows


def write_queue(rows: List[Dict[str, str]], queue_csv: str = QUEUE_CSV) -> None:
    ensure_queue_csv(queue_csv)
    with open(queue_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=QUEUE_HEADERS)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in QUEUE_HEADERS})
        f.flush()
        os.fsync(f.fileno())


def post_payload_fingerprint(row: Dict[str, str]) -> str:
    return compute_content_hash(
        {
            "post_id": row.get("post_id", ""),
            "platforms": row.get("platforms", ""),
            "media_type": row.get("media_type", ""),
            "local_media_path": row.get("local_media_path", ""),
            "public_media_url": row.get("public_media_url", ""),
            "caption": row.get("caption", ""),
            "scheduled_time": row.get("scheduled_time", ""),
        }
    )


def discover_meta_ids(token: str, env: Dict[str, str]) -> Tuple[str, str, str]:
    fb_page_id = env.get("FB_PAGE_ID", "")
    ig_user_id = env.get("IG_USER_ID", "")
    fb_page_token = env.get("FB_PAGE_ACCESS_TOKEN", "")
    graph_url = meta_graph_url(env)

    res = request_with_retry(
        "GET",
        f"{graph_url}/me/accounts",
        params={"fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": token},
        timeout=20,
    ).json()
    for p in res.get("data", []):
        if not fb_page_id or p.get("id") == fb_page_id:
            fb_page_id = p.get("id", fb_page_id)
            fb_page_token = p.get("access_token", fb_page_token) or token
            ig = p.get("instagram_business_account") or {}
            if ig.get("id"):
                ig_user_id = ig["id"]
            break
    return fb_page_id, (fb_page_token or token), ig_user_id


def publish_facebook(
    page_id: str,
    page_token: str,
    media_type: str,
    local_paths: List[str],
    caption: str,
    mode: str = "draft",
    schedule_unix: Optional[int] = None,
    graph_url: str = "https://graph.facebook.com/v22.0",
) -> str:
    if mode == "scheduled":
        now_ts = int(time.time())
        if not schedule_unix or schedule_unix < now_ts + 600 or schedule_unix > now_ts + 30 * 86400:
            raise ValueError("Facebook scheduled_publish_time must be 10 minutes to 30 days in the future.")

    data: Dict[str, Any] = {"access_token": page_token}
    if mode == "draft":
        data["published"] = "false"
        data["unpublished_content_type"] = "DRAFT"
    elif mode == "scheduled":
        data["published"] = "false"
        data["scheduled_publish_time"] = str(schedule_unix)
    else:
        data["published"] = "true"

    if media_type == "REELS" or (local_paths and local_paths[0].lower().endswith((".mp4", ".mov"))):
        data["description"] = caption
        resp = upload_file_bytes(
            f"{graph_url}/{page_id}/videos",
            local_paths[0],
            field_name="source",
            mime_type="video/mp4",
            data=data,
            timeout=90,
        )
    else:
        data["caption"] = caption
        resp = upload_file_bytes(
            f"{graph_url}/{page_id}/photos",
            local_paths[0],
            field_name="source",
            mime_type="image/png",
            data=data,
            timeout=60,
        )
    res = resp.json()
    if "error" in res:
        raise RuntimeError(f"Facebook publish error: {res['error']}")
    return f"FB:{res.get('post_id') or res.get('id')}"


def reconcile_recent_facebook_post(
    page_id: str,
    page_token: str,
    caption: str,
    *,
    mode: str = "live",
    graph_url: str = "https://graph.facebook.com/v22.0",
    lookback_seconds: int = 300,
) -> str:
    """Read-only double-check after AmbiguousDeliveryError to see if Facebook already created the post."""
    if not page_id or not page_token or page_id.startswith("<"):
        return ""
    edge = "scheduled_posts" if mode == "scheduled" else "posts"
    try:
        res = request_with_retry(
            "GET",
            f"{graph_url}/{page_id}/{edge}",
            params={"fields": "id,message,created_time", "limit": 10, "access_token": page_token},
            timeout=20,
        ).json()
    except Exception:
        return ""
    want = (caption or "").strip()
    now_ts = time.time()
    for item in res.get("data") or []:
        msg = (item.get("message") or "").strip()
        if not msg or msg != want:
            continue
        created_raw = str(item.get("created_time") or "").strip()
        if not created_raw:
            continue
        try:
            dt_obj = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
        except Exception:
            continue
        if abs(now_ts - dt_obj.timestamp()) > lookback_seconds:
            continue
        if item.get("id"):
            return f"FB:{item['id']}"
    return ""


def publish_instagram(
    ig_user_id: str,
    token: str,
    media_type: str,
    public_urls: List[str],
    caption: str,
    graph_url: str = "https://graph.facebook.com/v22.0",
) -> str:
    if not public_urls:
        raise ValueError("Instagram Graph API requires public HTTPS media URL(s).")
    assert_not_placeholder(urls=public_urls, context="Instagram live publish")

    if media_type == "REELS":
        c_res = request_with_retry(
            "POST",
            f"{graph_url}/{ig_user_id}/media",
            data={"media_type": "REELS", "video_url": public_urls[0], "caption": caption, "access_token": token},
            timeout=30,
        ).json()
    else:
        c_res = request_with_retry(
            "POST",
            f"{graph_url}/{ig_user_id}/media",
            data={"image_url": public_urls[0], "caption": caption, "access_token": token},
            timeout=30,
        ).json()
    if "error" in c_res or not c_res.get("id"):
        raise RuntimeError(f"Instagram container creation failed: {c_res}")

    cid = c_res["id"]
    p_res = request_with_retry(
        "POST",
        f"{graph_url}/{ig_user_id}/media_publish",
        data={"creation_id": cid, "access_token": token},
        timeout=30,
    ).json()
    if "error" in p_res or not p_res.get("id"):
        raise RuntimeError(f"Instagram media_publish failed: {p_res}")
    return f"IG:{p_res['id']}"


def execute_publish_due_ig(
    post_id: str,
    *,
    content_hash: str,
    dry_run: bool = False,
    queue_csv: str = QUEUE_CSV,
    env: Optional[Dict[str, str]] = None,
    ig_publisher=publish_instagram,
    id_discoverer=discover_meta_ids,
) -> Dict[str, Any]:
    """Publish a previously queued Instagram post (`IG_QUEUED_FOR_SCHEDULED_TIME`) once its scheduled time has arrived."""
    rows = read_queue(queue_csv)
    target = next((r for r in rows if r.get("post_id") == post_id), None)
    if not target:
        raise KeyError(f"Post ID '{post_id}' not found in {queue_csv}")
    if target.get("approval_status") != "IG_QUEUED_FOR_SCHEDULED_TIME":
        raise ValueError(f"Post '{post_id}' status is '{target.get('approval_status')}', expected 'IG_QUEUED_FOR_SCHEDULED_TIME'.")
    if target.get("ig_post_id"):
        return {"post_id": post_id, "status": "ALREADY_PUBLISHED_IG", "ig_post_id": target["ig_post_id"]}

    e = env if env is not None else load_env()
    tz_default = resolve_brand_timezone(e)
    sched_raw = target.get("scheduled_time") or ""
    sched_ts = parse_schedule_to_unix(sched_raw, tz_default)
    now_ts = int(time.time())
    if sched_ts and sched_ts > now_ts + 60:
        mins_left = int((sched_ts - now_ts) / 60)
        raise ValueError(f"Post '{post_id}' is not due yet ({mins_left} min remaining until '{sched_raw}').")

    caption = target.get("caption", "")
    assert_copy_compliant([caption], context=f"Due IG publish ({post_id})")
    expected_hash = post_payload_fingerprint(target)
    if not dry_run:
        # Enforce hash + expiry (for scheduled posts, allow up to 60 min past scheduled_time; never leak expected_hash!)
        if not content_hash or content_hash.strip().lower() != expected_hash.lower():
            raise PermissionError(
                f"Content hash mismatch for due IG post '{post_id}'. Supply the exact --content-hash from the staged preview."
            )
        require_recorded_approval(target, post_id, expected_hash=expected_hash)
        if sched_ts and (now_ts - sched_ts) > 3600:
            raise PermissionError(
                f"Scheduled IG post '{post_id}' is more than 60 minutes past its scheduled time '{sched_raw}'. Re-stage or re-approve before publishing."
            )

    token = e.get("META_ACCESS_TOKEN", "")
    graph_url = meta_graph_url(e)
    _, _, ig_id = id_discoverer(token, e) if (token and not dry_run) else ("", "", "<IG_USER_ID>")
    media_type = target.get("media_type", "IMAGE")
    public_urls = [u.strip() for u in (target.get("public_media_url") or "").split(",") if u.strip()]

    if dry_run:
        return {"post_id": post_id, "status": "IG_DUE_DRYRUN_READY", "ig_id": ig_id}

    target["approval_status"] = "IG_PUBLISHING"
    target["preview_notes"] = f"IG publish in flight at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
    write_queue(rows, queue_csv)
    try:
        ig_post_id = ig_publisher(ig_id, token, media_type, public_urls, caption, graph_url=graph_url)
        target["ig_post_id"] = ig_post_id
        target["meta_post_ids"] = ";".join(x for x in [target.get("fb_post_id", ""), ig_post_id] if x)
        target["approval_status"] = "PUBLISHED"
        target["preview_notes"] = f"Published queued IG post at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
        write_queue(rows, queue_csv)
        return {"post_id": post_id, "status": "PUBLISHED", "fb_post_id": target.get("fb_post_id", ""), "ig_post_id": ig_post_id}
    except AmbiguousDeliveryError as exc:
        target["approval_status"] = "IG_UNKNOWN_VERIFY_IN_META"
        target["preview_notes"] = f"UNKNOWN (IG timeout/drop — verify in Instagram before retrying): {exc}"
        write_queue(rows, queue_csv)
        raise
    except Exception as exc:
        target["approval_status"] = "FAILED"
        target["preview_notes"] = f"FAILED (IG due publish): {exc}"
        write_queue(rows, queue_csv)
        raise


def execute_publish_approved(
    post_id: str,
    *,
    content_hash: str,
    dry_run: bool = False,
    publish_now_if_under_10m: bool = False,
    queue_csv: str = QUEUE_CSV,
    env: Optional[Dict[str, str]] = None,
    fb_publisher=publish_facebook,
    ig_publisher=publish_instagram,
    id_discoverer=discover_meta_ids,
    fb_reconciler=reconcile_recent_facebook_post,
) -> Dict[str, Any]:
    """Publish or schedule an approved post, writing in-flight state BEFORE POST and reconciling on ambiguous drops."""
    rows = read_queue(queue_csv)
    target = next((r for r in rows if r.get("post_id") == post_id), None)
    if not target:
        raise KeyError(f"Post ID '{post_id}' not found in {queue_csv}")

    cur_status = str(target.get("approval_status") or "").strip().upper()
    if cur_status == "PUBLISHED":
        return {
            "post_id": post_id,
            "status": "ALREADY_PUBLISHED",
            "fb_post_id": target.get("fb_post_id", ""),
            "ig_post_id": target.get("ig_post_id", ""),
            "results": ["ALREADY_PUBLISHED"],
        }
    if cur_status in {"FB_PUBLISHING", "FB_UNKNOWN_VERIFY_IN_META", "IG_PUBLISHING", "IG_UNKNOWN_VERIFY_IN_META"} and not dry_run:
        raise RuntimeError(
            f"Refusing to double-post '{post_id}': current status is '{cur_status}'. "
            "Verify in Meta Business Suite first and record the post ID or clear the unknown state explicitly."
        )

    caption = target.get("caption", "")
    assert_copy_compliant([caption], context=f"Organic publish ({post_id})")

    e = env if env is not None else load_env()
    tz_default = resolve_brand_timezone(e)
    sched_raw = target.get("scheduled_time") or ""
    sched_ts = parse_schedule_to_unix(sched_raw, tz_default)
    platforms = (target.get("platforms") or "IG+FB").upper()
    now_ts = int(time.time())
    is_future = bool(sched_ts and sched_ts > now_ts + 60)
    is_short_fb_window = bool(sched_ts and now_ts + 60 < sched_ts < now_ts + 600)

    expected_hash = post_payload_fingerprint(target)
    if not dry_run:
        approved_at = require_recorded_approval(target, post_id, expected_hash=expected_hash)
        require_single_item_approval(
            post_id,
            "Live organic social publish",
            expected_hash=expected_hash,
            provided_hash=content_hash,
            approved_at=approved_at,
        )

    token = e.get("META_ACCESS_TOKEN", "")
    graph_url = meta_graph_url(e)
    page_id, page_tok, ig_id = id_discoverer(token, e) if (token and not dry_run) else ("<FB_PAGE_ID>", "", "<IG_USER_ID>")
    media_type = target.get("media_type", "IMAGE")
    local_paths = [p.strip() for p in (target.get("local_media_path") or "").split(",") if p.strip()]
    public_urls = [u.strip() for u in (target.get("public_media_url") or "").split(",") if u.strip()]

    results: List[str] = []
    try:
        # 1. Facebook: handle Meta's 10-min minimum scheduled_publish_time window gracefully
        if "FB" in platforms and not target.get("fb_post_id"):
            if is_short_fb_window and not publish_now_if_under_10m:
                target["approval_status"] = "QUEUED_SHORT_WINDOW"
                target["preview_notes"] = (
                    f"Scheduled time '{sched_raw}' is 1-10 min ahead (Meta FB API requires >=10 min for native scheduling). "
                    "Wait until scheduled time or re-run with --publish-now-if-under-10m."
                )
                write_queue(rows, queue_csv)
                return {
                    "post_id": post_id,
                    "status": "QUEUED_SHORT_WINDOW",
                    "fb_post_id": "",
                    "ig_post_id": target.get("ig_post_id", ""),
                    "results": ["FB_QUEUED_SHORT_WINDOW"],
                }
            fb_mode = "live" if (not is_future or (is_short_fb_window and publish_now_if_under_10m)) else "scheduled"
            if dry_run:
                results.append(f"FB_DRYRUN:{fb_mode}")
            else:
                # Persist FB_PUBLISHING BEFORE HTTP POST so crashes/drops NEVER silently double-post (#4, #6)
                target["approval_status"] = "FB_PUBLISHING"
                target["preview_notes"] = f"Facebook {fb_mode} publish in flight..."
                write_queue(rows, queue_csv)
                try:
                    fb_id = fb_publisher(
                        page_id, page_tok, media_type, local_paths, caption,
                        mode=fb_mode,
                        schedule_unix=sched_ts if fb_mode == "scheduled" else None,
                        graph_url=graph_url,
                    )
                except AmbiguousDeliveryError as amb_exc:
                    found_fb = fb_reconciler(page_id, page_tok, caption, mode=fb_mode, graph_url=graph_url)
                    if found_fb:
                        fb_id = found_fb
                    else:
                        target["approval_status"] = "FB_UNKNOWN_VERIFY_IN_META"
                        target["preview_notes"] = f"UNKNOWN (FB drop/timeout — verify in Facebook before retrying): {amb_exc}"
                        write_queue(rows, queue_csv)
                        raise
                target["fb_post_id"] = fb_id
                target["meta_post_ids"] = ";".join(x for x in [target.get("fb_post_id", ""), target.get("ig_post_id", "")] if x)
                write_queue(rows, queue_csv)  # Immediate persistence before IG call!
                results.append(fb_id)

        # 2. Instagram: NEVER publish early when scheduled in the future; queue IG for publish-due-ig
        if "IG" in platforms and not target.get("ig_post_id"):
            if is_future and not (is_short_fb_window and publish_now_if_under_10m):
                target["approval_status"] = "IG_QUEUED_FOR_SCHEDULED_TIME"
                target["preview_notes"] = (
                    f"FB scheduled natively ({target.get('fb_post_id') or 'none'}); "
                    f"IG held until {sched_raw}. Run --action publish-due-ig --post-id {post_id} with the staged --content-hash at scheduled time."
                )
                write_queue(rows, queue_csv)
                results.append("IG_QUEUED_FOR_SCHEDULED_TIME")
            elif dry_run:
                results.append("IG_DRYRUN:live")
            else:
                target["approval_status"] = "IG_PUBLISHING"
                target["preview_notes"] = "Instagram live publish in flight..."
                write_queue(rows, queue_csv)
                try:
                    ig_post_id = ig_publisher(ig_id, token, media_type, public_urls, caption, graph_url=graph_url)
                except AmbiguousDeliveryError as amb_ig:
                    target["approval_status"] = "IG_UNKNOWN_VERIFY_IN_META"
                    target["preview_notes"] = f"UNKNOWN (IG drop/timeout — verify in Instagram before retrying): {amb_ig}"
                    write_queue(rows, queue_csv)
                    raise
                target["ig_post_id"] = ig_post_id
                target["meta_post_ids"] = ";".join(x for x in [target.get("fb_post_id", ""), target.get("ig_post_id", "")] if x)
                target["approval_status"] = "PUBLISHED"
                write_queue(rows, queue_csv)
                results.append(ig_post_id)
        elif (not is_future or (is_short_fb_window and publish_now_if_under_10m)) and not dry_run:
            target["approval_status"] = "PUBLISHED"
            write_queue(rows, queue_csv)
    except AmbiguousDeliveryError:
        raise
    except Exception as exc:
        target["approval_status"] = "FAILED"
        target["preview_notes"] = f"FAILED: {exc}"
        write_queue(rows, queue_csv)
        raise

    return {
        "post_id": post_id,
        "status": target.get("approval_status"),
        "fb_post_id": target.get("fb_post_id", ""),
        "ig_post_id": target.get("ig_post_id", ""),
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardened Instagram & Facebook Organic Scheduler.")
    parser.add_argument("--action", required=True, choices=["stage", "push-fb-draft", "approve", "publish-approved", "publish-due-ig"])
    parser.add_argument("--post-id", default="")
    parser.add_argument("--content-hash", default="", help="12-char SHA-256 hash shown when staged")
    parser.add_argument("--sku-id", default="hero-product-a")
    parser.add_argument("--platforms", default="IG+FB")
    parser.add_argument("--media-type", default="IMAGE", choices=["IMAGE", "REELS", "CAROUSEL"])
    parser.add_argument("--media-path", default="")
    parser.add_argument("--public-url", default="")
    parser.add_argument("--caption", default="")
    parser.add_argument("--schedule-time", default="")
    parser.add_argument("--publish-now-if-under-10m", action="store_true", help="Publish immediately if a scheduled post drifted into Meta's <10 min window")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    ensure_queue_csv()
    env = load_env()
    tz_default = resolve_brand_timezone(env)

    if args.action in ("stage", "push-fb-draft"):
        if not args.media_path or not args.caption:
            raise ValueError("--media-path and --caption are required for stage / push-fb-draft.")
        assert_copy_compliant([args.caption], context=f"Organic post stage ({args.sku_id})")
        if args.schedule_time:
            sched_ts = parse_schedule_to_unix(args.schedule_time, tz_default)
            now_ts = int(time.time())
            if sched_ts and "FB" in args.platforms.upper() and (now_ts + 60 < sched_ts < now_ts + 600):
                raise ValueError(
                    "Facebook API requires scheduled posts to be at least 10 minutes in the future (10 min to 30 days). "
                    "Either schedule >= 15 minutes ahead, or omit --schedule-time to publish immediately upon approval."
                )
        post_id = f"POST-{int(time.time())}"
        row = {
            "post_id": post_id,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "scheduled_time": args.schedule_time or "Immediate upon approval",
            "sku_id": args.sku_id,
            "platforms": args.platforms,
            "media_type": args.media_type,
            "local_media_path": args.media_path,
            "public_media_url": args.public_url,
            "caption": args.caption,
            "approval_status": "PENDING_APPROVAL",
            "fb_review_mode": "LOCAL_ONLY",
            "fb_post_id": "",
            "ig_post_id": "",
            "meta_post_ids": "",
            "preview_notes": "Review exact payload and hash in chat before publish-approved.",
        }
        row["content_hash"] = post_payload_fingerprint(row)
        rows = read_queue()
        rows.append(row)
        write_queue(rows)
        print(json.dumps({"ok": True, "post_id": post_id, "content_hash": row["content_hash"]}, indent=2))
        return 0

    if args.action == "approve":
        rows = read_queue()
        target = next((r for r in rows if r.get("post_id") == args.post_id), None)
        if not target:
            raise KeyError(f"Post ID '{args.post_id}' not found.")
        if target.get("approval_status") not in {"PENDING_APPROVAL", "APPROVED", "QUEUED_SHORT_WINDOW", "FAILED"}:
            raise ValueError(f"Post '{args.post_id}' cannot be approved in status '{target.get('approval_status')}'.")
        for field in ("platforms", "scheduled_time", "local_media_path", "public_media_url", "caption"):
            print(f"{field}: {target.get(field, '')}")
        record_approval(target, args.post_id, "Organic social publish", expected_hash=post_payload_fingerprint(target), provided_hash=args.content_hash)
        write_queue(rows)
        print(json.dumps({"ok": True, "post_id": args.post_id, "approval_status": "APPROVED"}, indent=2))
        return 0

    if args.action == "publish-approved":
        if not args.post_id:
            raise ValueError("--post-id is required for publish-approved.")
        if not args.confirm_live and not args.dry_run:
            raise PermissionError("Refusing live publish: pass --confirm-live --content-hash <HASH> or --dry-run.")
        out = execute_publish_approved(
            args.post_id,
            content_hash=args.content_hash,
            dry_run=args.dry_run,
            publish_now_if_under_10m=args.publish_now_if_under_10m,
            env=env,
        )
        print(json.dumps(out, indent=2))
        return 0

    if args.action == "publish-due-ig":
        if not args.post_id:
            raise ValueError("--post-id is required for publish-due-ig.")
        if not args.confirm_live and not args.dry_run:
            raise PermissionError("Refusing live IG publish: pass --confirm-live --content-hash <HASH> or --dry-run.")
        out = execute_publish_due_ig(args.post_id, content_hash=args.content_hash, dry_run=args.dry_run, env=env)
        print(json.dumps(out, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
