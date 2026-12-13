#!/usr/bin/env python3
"""
Official Meta Marketing API Campaign Builder (PAUSED Safety Mode)

Hardened Guarantees:
- Zero hardcoded US country default: resolves country from --countries -> brand/brand_tokens.json -> .env (DEFAULT_AD_COUNTRIES), failing loudly if unset.
- Valid Meta Graph API targeting schema: human-readable region/interest notes are stored in blueprint['targeting_resolution_notes'], never injected as invalid keys into adset_payload['targeting'].
- Deterministic compliance & placeholder URL guards via scripts/compliance_check.py.
- Configurable Meta Graph API version + exponential-backoff retries via scripts/http_client.py.
- Calls Meta API BEFORE writing outputs/meta_campaigns_registry.csv so real campaign_id (and optional adset_id via --push-adset) is persisted instead of 'READY'.
"""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import math
import mimetypes
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from compliance_check import (  # noqa: E402
    assert_copy_compliant,
    assert_not_placeholder,
    check_placeholder_value,
)
from http_client import AmbiguousDeliveryError, meta_graph_url, request_with_retry, upload_file_bytes  # noqa: E402
from meta_catalog_manager import (  # noqa: E402
    build_product_set_filter,
    discover_catalog_id,
    resolve_sku_group_ids,
)
import paths as studio_paths  # noqa: E402

CAMPAIGNS_CSV = str(studio_paths.META_CAMPAIGNS_CSV)

CAMPAIGN_TYPE_MAP: Dict[str, Dict[str, str]] = {
    "CTWA": {
        "label": "Click-to-WhatsApp Conversations Campaign (CTWA)",
        "objective": "OUTCOME_ENGAGEMENT",
        "destination_type": "WHATSAPP",
        "optimization_goal": "CONVERSATIONS",
        "billing_event": "IMPRESSIONS",
        "cta_type": "WHATSAPP_MESSAGE",
    },
    "RC": {
        "label": "Reach / Brand Awareness Campaign (RC)",
        "objective": "OUTCOME_AWARENESS",
        "destination_type": "WEBSITE",
        "optimization_goal": "REACH",
        "billing_event": "IMPRESSIONS",
        "cta_type": "LEARN_MORE",
    },
    "VC": {
        "label": "Views Campaign (VC — Content / Page / Ad Views)",
        "objective": "OUTCOME_ENGAGEMENT",
        "destination_type": "ON_AD",
        "optimization_goal": "POST_ENGAGEMENT",
        "billing_event": "IMPRESSIONS",
        "cta_type": "LEARN_MORE",
    },
    "LC": {
        "label": "Link Clicks / Website Traffic / Leads Campaign (LC)",
        "objective": "OUTCOME_TRAFFIC",
        "destination_type": "WEBSITE",
        "optimization_goal": "LANDING_PAGE_VIEWS",
        "billing_event": "IMPRESSIONS",
        "cta_type": "SHOP_NOW",
    },
    "PC": {
        "label": "Purchase / Sales Conversion Performance Campaign (PC)",
        "objective": "OUTCOME_SALES",
        "destination_type": "WEBSITE",
        "optimization_goal": "OFFSITE_CONVERSIONS",
        "billing_event": "IMPRESSIONS",
        "cta_type": "SHOP_NOW",
    },
}

GENDER_MAP = {
    "all": [1, 2],
    "men": [1],
    "women": [2],
}

PLACEMENT_PRESETS = {
    "open_all_with_stories": {
        "publisher_platforms": ["facebook", "instagram"],
        "facebook_positions": ["feed", "facebook_reels", "story", "video_feeds"],
        "instagram_positions": ["stream", "reels", "story", "explore"],
        "note": "Open to FB + IG Feed, Reels & Stories (Audience Network excluded)",
    },
    "reels_and_feed_only": {
        "publisher_platforms": ["facebook", "instagram"],
        "facebook_positions": ["feed", "facebook_reels"],
        "instagram_positions": ["stream", "reels"],
        "note": "FB + IG Feed & Reels only (Stories & Audience Network excluded)",
    },
    "instagram_only": {
        "publisher_platforms": ["instagram"],
        "facebook_positions": [],
        "instagram_positions": ["stream", "reels", "story", "explore"],
        "note": "Instagram Feed, Reels, Stories & Explore only",
    },
}

ISO_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")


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


def load_json_if_exists(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_video_file(path_str: str) -> bool:
    return str(path_str).lower().endswith((".mp4", ".mov", ".m4v"))


def resolve_target_countries(cli_countries: str, brand_tokens: Dict[str, Any], env: Dict[str, str]) -> List[str]:
    """
    Resolve ISO-2 target countries without ever silently defaulting to 'US'.
    Order: --countries -> brand_tokens.json (market.country_iso2 / default_country) -> .env (DEFAULT_AD_COUNTRIES).
    """
    market = brand_tokens.get("market") or {}
    raw = (
        (cli_countries or "").strip()
        or str(market.get("country_iso2") or brand_tokens.get("default_ad_countries") or brand_tokens.get("default_country") or "").strip()
        or (env.get("DEFAULT_AD_COUNTRIES") or os.environ.get("DEFAULT_AD_COUNTRIES") or "").strip()
    )
    if not raw:
        raise ValueError(
            "Target country is required (no silent 'US' default). Pass --countries <ISO2> (e.g. --countries IN or --countries GB), "
            "set 'market.country_iso2' in brand/brand_tokens.json, or set DEFAULT_AD_COUNTRIES in local .env."
        )
    codes = [c.strip().upper() for c in raw.split(",") if c.strip()]
    invalid = [c for c in codes if not ISO_COUNTRY_RE.match(c)]
    if not codes or invalid:
        raise ValueError(
            f"Invalid ISO-3166-1 alpha-2 country code(s): {invalid or raw}. Expected 2-letter codes like 'IN' or 'GB,IE'."
        )
    return codes


ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
# Official Meta Marketing API currency offsets (minor unit multipliers):
#   - offset 1:    Zero-decimal currencies (sending 100x would cause a 100x overspend!)
#   - offset 1000: Three-decimal currencies (fils/millimes — sending 100x would under-allocate by 10x)
#   - offset 100:  Standard two-decimal currencies (INR, USD, GBP, EUR, AED, etc.)
ZERO_DECIMAL_CURRENCIES = {
    "BIF", "CLP", "COP", "CRC", "DJF", "GNF", "HUF", "IDR", "ISK", "JPY",
    "KMF", "KRW", "MGA", "PYG", "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
}
THREE_DECIMAL_CURRENCIES = {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}


def get_currency_offset(currency_code: str) -> int:
    """Return Meta Marketing API minor-unit multiplier (1, 100, or 1000) for an ISO-4217 currency code."""
    code = (currency_code or "").strip().upper()
    if not ISO_CURRENCY_RE.match(code):
        raise ValueError(f"Invalid ISO-4217 currency code '{currency_code}' for budget conversion.")
    if code in ZERO_DECIMAL_CURRENCIES:
        return 1
    if code in THREE_DECIMAL_CURRENCIES:
        return 1000
    return 100


def convert_budget_to_minor_units(amount_major: Any, currency_code: str) -> Tuple[int, int]:
    """Convert a major-unit budget (e.g. 500 INR, 5000 JPY, 10.500 KWD) to exact Meta integer minor units via Decimal.

    Returns (budget_minor_int, offset). Refuses zero/negative, NaN/Inf, or sub-minor fractional inputs.
    """
    offset = get_currency_offset(currency_code)
    try:
        dec_val = Decimal(str(amount_major).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric budget '{amount_major}' for {currency_code}.") from exc
    if not dec_val.is_finite() or dec_val <= 0:
        raise ValueError(f"Budget must be a finite positive number (got '{amount_major}' {currency_code}).")
    scaled = dec_val * Decimal(offset)
    if scaled != scaled.to_integral_value():
        raise ValueError(
            f"Budget '{amount_major} {currency_code}' has sub-minor fractional digits for offset={offset} "
            f"(scaled={scaled}). Provide an exact amount in {currency_code}."
        )
    minor_int = int(scaled.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minor_int <= 0:
        raise ValueError(f"Converted minor-unit budget must be > 0 (got {minor_int} for {amount_major} {currency_code}).")
    return minor_int, offset


def resolve_spend_currency(cli_currency: str, brand_tokens: Dict[str, Any], env: Dict[str, str]) -> str:
    """Resolve explicit ISO-4217 spend currency (no silent USD/INR default)."""
    market = brand_tokens.get("market") or {}
    raw = (
        (cli_currency or "").strip()
        or str(market.get("currency_code") or brand_tokens.get("currency_code") or "").strip()
        or (env.get("BRAND_CURRENCY_CODE") or os.environ.get("BRAND_CURRENCY_CODE") or "").strip()
    ).upper()
    if not raw or not ISO_CURRENCY_RE.match(raw):
        raise ValueError(
            f"Spend currency is required (got '{raw or 'unset'}' — no silent default). "
            "Pass --currency <ISO-4217> (e.g. --currency INR or --currency USD), set market.currency_code during onboarding, or set BRAND_CURRENCY_CODE in .env."
        )
    return raw


def verify_meta_account_currency(ad_account_id: str, token: str, expected_currency: str, graph_base: str) -> str:
    """Confirm the Meta Ad Account billing currency matches expected_currency before creating paid objects."""
    resp = request_with_retry(
        "GET",
        f"{graph_base}/{ad_account_id}",
        params={"fields": "id,currency,name", "access_token": token},
        timeout=20,
    ).json()
    if "error" in resp:
        raise RuntimeError(f"Failed to verify Meta Ad Account currency: {resp['error']}")
    acct_cur = str(resp.get("currency") or "").strip().upper()
    if acct_cur and acct_cur != expected_currency.upper():
        raise ValueError(
            f"Currency mismatch! Requested budget in {expected_currency}, but Meta Ad Account {ad_account_id} bills in {acct_cur}. "
            "Refusing to push to prevent accidental cross-currency overspend."
        )
    return acct_cur or expected_currency


def parse_goals_daily_budget_cap(goals_path: Path = studio_paths.GOALS_MD) -> Tuple[Optional[float], Optional[str]]:
    """Parse CEO/Strategist 'Daily Budget Cap: <amount> <ISO3>' from ops/goals.md if explicitly set."""
    if not goals_path.exists():
        return None, None
    txt = goals_path.read_text(encoding="utf-8", errors="ignore")
    for line in txt.splitlines():
        low = line.lower().strip()
        if "daily budget cap" not in low:
            continue
        # Only skip unfilled template placeholder markers (never skip real lines that include 'e.g.' notes!)
        if "<" in line and ">" in line and "unset" in low:
            continue
        if re.search(r"daily\s+budget\s+cap\s*:?\*?\*?\s*(?:unset|none|null|tbd)\b", low):
            continue
        m = re.search(
            r"Daily\s+Budget\s+Cap\s*:?\*?\*?\s*(?:[₹$£€¥]|Rs\.?)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([A-Z]{3})\b",
            line,
            flags=re.IGNORECASE,
        )
        if m:
            return float(m.group(1).replace(",", "")), m.group(2).upper()
    return None, None


def resolve_budget_cap(
    brand_tokens: Dict[str, Any],
    expected_currency: str,
    *,
    goals_path: Path = studio_paths.GOALS_MD,
    rules_path: Path = studio_paths.RED_FLAG_RULES_JSON,
) -> Tuple[Optional[float], str]:
    """
    Resolve CEO/Strategist daily budget cap in explicit currency (never a hardcoded unitless 500).
    Priority: 1) ops/goals.md ('Daily Budget Cap: <N> <ISO3>') -> 2) brand_tokens.json (market.daily_budget_cap)
              -> 3) ops/red_flag_rules.json (paid_media.max_daily_spend with matching currency_code).
    Returns (cap_amount_or_None, source_label).
    """
    # 1. CEO/Strategist cap in ops/goals.md
    g_cap, g_cur = parse_goals_daily_budget_cap(goals_path)
    if g_cap is not None and g_cap > 0:
        if g_cur and g_cur != expected_currency:
            raise ValueError(
                f"Budget cap currency mismatch: ops/goals.md specifies {g_cap:g} {g_cur}, but campaign currency is {expected_currency}."
            )
        return g_cap, f"ops/goals.md ({g_cap:g} {g_cur or expected_currency})"

    # 2. Onboarding cap in brand/brand_tokens.json -> market.daily_budget_cap
    market = brand_tokens.get("market") or {}
    m_cap = market.get("daily_budget_cap")
    m_cur = str(market.get("currency_code") or "").strip().upper()
    if m_cap is not None and float(m_cap) > 0:
        if m_cur and m_cur != expected_currency:
            raise ValueError(
                f"Budget cap currency mismatch: brand_tokens.json specifies {m_cap} {m_cur}, but campaign currency is {expected_currency}."
            )
        return float(m_cap), f"brand_tokens.json ({float(m_cap):g} {m_cur or expected_currency})"

    # 3. Optional override in ops/red_flag_rules.json (fail loudly on corrupt JSON so cap cannot be silently disabled!)
    if rules_path.exists():
        try:
            rules = json.loads(rules_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Corrupt JSON in {rules_path}: {exc}. Fix the rules file before creating campaigns.") from exc
        pm = (rules.get("thresholds") or {}).get("paid_media") or {}
        r_cap = pm.get("max_daily_spend")
        r_cur = str(pm.get("currency_code") or "").strip().upper()
        if r_cap is not None and float(r_cap) > 0:
            if r_cur and r_cur != expected_currency:
                raise ValueError(
                    f"Budget cap currency mismatch: ops/red_flag_rules.json specifies {r_cap} {r_cur}, but campaign currency is {expected_currency}."
                )
            return float(r_cap), f"ops/red_flag_rules.json ({float(r_cap):g} {r_cur or expected_currency})"

    return None, "unset (CEO/Strategist campaign budget)"


def upload_meta_image(ad_account_id: str, image_path: str, token: str, graph_base: str) -> str:
    """Upload a local image to /{ad_account_id}/adimages and return its image_hash."""
    if not image_path or not os.path.exists(image_path):
        raise FileNotFoundError(f"Image file not found for Meta upload: '{image_path}'")
    mime, _ = mimetypes.guess_type(image_path)
    img_res = upload_file_bytes(
        f"{graph_base}/{ad_account_id}/adimages",
        image_path,
        field_name="filename",
        mime_type=mime or "image/png",
        data={"access_token": token},
        timeout=60,
    ).json()
    img_hash = next(iter((img_res.get("images") or {}).values()), {}).get("hash", "")
    if not img_hash:
        raise RuntimeError(f"Meta adimages upload failed for '{image_path}': {img_res}")
    return str(img_hash)


def upload_meta_video(
    ad_account_id: str,
    video_path: str,
    token: str,
    graph_base: str,
    poll_timeout_s: int = 120,
    poll_interval_s: float = 3.0,
) -> str:
    """Upload a local video to /{ad_account_id}/advideos and poll until ready."""
    if not video_path or not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found for Meta upload: '{video_path}'")
    mime, _ = mimetypes.guess_type(video_path)
    vid_res = upload_file_bytes(
        f"{graph_base}/{ad_account_id}/advideos",
        video_path,
        field_name="source",
        mime_type=mime or "video/mp4",
        data={"access_token": token},
        timeout=120,
    ).json()
    video_id = str(vid_res.get("id") or "")
    if not video_id:
        raise RuntimeError(f"Meta advideos upload failed for '{video_path}': {vid_res}")

    deadline = time.time() + max(0, poll_timeout_s)
    while True:
        st_res = request_with_retry(
            "GET",
            f"{graph_base}/{video_id}",
            params={"fields": "status", "access_token": token},
            timeout=20,
        ).json()
        vstatus = str(((st_res.get("status") or {}).get("video_status")) or "ready").lower()
        if vstatus == "ready":
            return video_id
        if vstatus == "error":
            raise RuntimeError(f"Meta video processing failed for video_id={video_id}: {st_res}")
        if time.time() >= deadline:
            raise TimeoutError(f"Meta video {video_id} still '{vstatus}' after {poll_timeout_s}s.")
        time.sleep(poll_interval_s)


def create_paused_creative_and_ad(
    ad_account_id: str,
    adset_id: str,
    creative_spec: Dict[str, Any],
    token: str,
    graph_base: str,
    *,
    video_thumb_path: str = "",
) -> Dict[str, str]:
    """Upload media (if needed) and create PAUSED AdCreative + Ad for STATIC, VIDEO, CAROUSEL, or CATALOG."""
    fmt = str(creative_spec.get("format") or "STATIC").upper()
    story_spec = json.loads(json.dumps(creative_spec.get("object_story_spec") or {}))
    if not story_spec.get("page_id") or str(story_spec.get("page_id")).startswith("<"):
        raise RuntimeError("FB_PAGE_ID must be configured in .env before pushing AdCreatives to Meta.")
    # Use Meta Graph API v22+ instagram_user_id (migrating deprecated instagram_actor_id if present)
    if "instagram_actor_id" in story_spec and "instagram_user_id" not in story_spec:
        story_spec["instagram_user_id"] = story_spec.pop("instagram_actor_id")
    if str(story_spec.get("instagram_user_id") or "").startswith("<"):
        story_spec.pop("instagram_user_id", None)

    cr_data: Dict[str, Any] = {
        "name": creative_spec.get("name", f"Creative_{fmt}"),
        "access_token": token,
    }
    if creative_spec.get("url_tags"):
        cr_data["url_tags"] = creative_spec["url_tags"]
    wa_spec = creative_spec.get("whatsapp_conversation_spec")
    if wa_spec:
        cr_data["whatsapp_conversation_spec"] = json.dumps(wa_spec)
        if isinstance(story_spec.get("link_data"), dict) and wa_spec.get("greeting_text"):
            story_spec["link_data"].setdefault("page_welcome_message", json.dumps(wa_spec))
        elif isinstance(story_spec.get("video_data"), dict) and wa_spec.get("greeting_text"):
            story_spec["video_data"].setdefault("page_welcome_message", json.dumps(wa_spec))

    if fmt == "STATIC":
        img_hash = upload_meta_image(ad_account_id, str(creative_spec.get("local_media_path") or ""), token, graph_base)
        story_spec["link_data"]["image_hash"] = img_hash
    elif fmt == "VIDEO":
        vid_id = upload_meta_video(ad_account_id, str(creative_spec.get("local_media_path") or ""), token, graph_base)
        story_spec["video_data"]["video_id"] = vid_id
        if video_thumb_path and os.path.exists(video_thumb_path):
            story_spec["video_data"]["image_hash"] = upload_meta_image(ad_account_id, video_thumb_path, token, graph_base)
    elif fmt == "CAROUSEL":
        clean_attachments = []
        for att in story_spec["link_data"].get("child_attachments", []):
            att_copy = dict(att)
            m_path = str(att_copy.pop("local_media_path", "") or "")
            m_type = str(att_copy.pop("media_type", "IMAGE") or "IMAGE").upper()
            if m_type == "VIDEO":
                att_copy["video_id"] = upload_meta_video(ad_account_id, m_path, token, graph_base)
                att_copy.pop("image_hash", None)
            else:
                att_copy["image_hash"] = upload_meta_image(ad_account_id, m_path, token, graph_base)
                att_copy.pop("video_id", None)
            clean_attachments.append(att_copy)
        story_spec["link_data"]["child_attachments"] = clean_attachments
    elif fmt == "CATALOG":
        pset_id = str(creative_spec.get("product_set_id") or "")
        if not pset_id or pset_id.startswith("<"):
            raise RuntimeError(f"CATALOG AdCreative requires a live Meta product_set_id (got '{pset_id}').")
        cr_data["product_set_id"] = pset_id
    else:
        raise ValueError(f"Unsupported AdCreative format: '{fmt}'")

    cr_data["object_story_spec"] = json.dumps(story_spec)
    cr_res = request_with_retry("POST", f"{graph_base}/{ad_account_id}/adcreatives", data=cr_data, timeout=30).json()
    if not cr_res.get("id"):
        raise RuntimeError(f"Meta AdCreative ({fmt}) creation failed: {cr_res}")
    creative_id = str(cr_res["id"])

    ad_res = request_with_retry(
        "POST",
        f"{graph_base}/{ad_account_id}/ads",
        data={
            "name": f"{creative_spec.get('name', fmt)}_Ad",
            "adset_id": adset_id,
            "creative": json.dumps({"creative_id": creative_id}),
            "status": "PAUSED",
            "access_token": token,
        },
        timeout=30,
    ).json()
    if not ad_res.get("id"):
        raise RuntimeError(f"Meta Ad ({fmt}) creation failed: {ad_res}")
    ad_id = str(ad_res["id"])
    return {"format": fmt, "creative_id": creative_id, "ad_id": ad_id}


def fetch_ad_preview_and_links(
    ad_account_id: str,
    campaign_id: str,
    ad_ids: List[str],
    token: str,
    graph_base: str,
    run_id: str = "",
) -> Dict[str, Any]:
    """Build Meta Ads Manager deep link and fetch official Meta ad preview links/iframes for created paused ads."""
    acct_num = re.sub(r"^act_", "", str(ad_account_id or "").strip())
    ads_manager_url = (
        f"https://adsmanager.facebook.com/adsmanager/manage/ads?act={acct_num}&selected_campaign_ids={campaign_id}"
        if (acct_num and campaign_id and campaign_id not in {"STAGED_ONLY", "PENDING_TOKEN"})
        else ""
    )
    previews: List[Dict[str, str]] = []
    shareable_links: List[str] = []
    iframe_blocks: List[str] = []

    for ad_id in ad_ids:
        share_url = ""
        iframe_html = ""
        try:
            sh_res = request_with_retry(
                "GET",
                f"{graph_base}/{ad_id}",
                params={"fields": "preview_shareable_link", "access_token": token},
                timeout=20,
            ).json()
            share_url = str(sh_res.get("preview_shareable_link") or "")
        except Exception:
            pass
        try:
            pv_res = request_with_retry(
                "GET",
                f"{graph_base}/{ad_id}/previews",
                params={"ad_format": "INSTAGRAM_STANDARD", "access_token": token},
                timeout=20,
            ).json()
            iframe_html = str(((pv_res.get("data") or [{}])[0]).get("body") or "")
        except Exception:
            pass

        previews.append({"ad_id": ad_id, "preview_shareable_link": share_url, "iframe_html": iframe_html})
        if share_url:
            shareable_links.append(share_url)
        if iframe_html:
            iframe_blocks.append(f"<div style='margin:16px 0'><h3>Ad {ad_id}</h3>{iframe_html}</div>")

    preview_html_path = ""
    if iframe_blocks or ads_manager_url:
        studio_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        preview_html_path = str(studio_paths.OUTPUTS_DIR / f"meta_ad_preview_{run_id or campaign_id}.html")
        html_doc = (
            "<!doctype html><html><head><meta charset='utf-8'><title>Meta Ad Previews (PAUSED)</title></head>"
            "<body style='font-family:sans-serif;padding:24px;background:#14171A;color:#fff'>"
            f"<h1>Meta PAUSED Campaign Preview ({campaign_id})</h1>"
            f"<p><a style='color:#D9A441' href='{ads_manager_url}' target='_blank'>Open in Meta Ads Manager</a></p>"
            + "".join(iframe_blocks or ["<p>Preview iframes available inside Meta Ads Manager link above.</p>"])
            + "</body></html>"
        )
        with open(preview_html_path, "w", encoding="utf-8") as f:
            f.write(html_doc)

    return {
        "ads_manager_url": ads_manager_url,
        "shareable_links": shareable_links,
        "preview_html_path": preview_html_path,
        "ad_previews": previews,
    }


def resolve_regions_via_meta(region_names: List[str], countries: List[str], token: str, graph_base: str) -> List[str]:
    """Look up Meta numeric geo region keys via /search?type=adgeolocation; requires exact match in target countries."""
    keys: List[str] = []
    unresolved: List[str] = []
    country_set = {c.upper() for c in countries}
    for name in region_names:
        matched_key = ""
        suggestions: List[str] = []
        for cc in countries:
            resp = request_with_retry(
                "GET",
                f"{graph_base}/search",
                params={"type": "adgeolocation", "location_types": '["region"]', "q": name, "country_code": cc, "access_token": token},
                timeout=20,
            ).json()
            if "error" in resp:
                raise RuntimeError(f"Meta adgeolocation search failed for '{name}': {resp['error']}")
            hits = resp.get("data") or []
            exact = next(
                (
                    h for h in hits
                    if str(h.get("name", "")).strip().lower() == name.strip().lower()
                    and str(h.get("country_code", cc)).upper() in country_set
                    and h.get("key")
                ),
                None,
            )
            if exact:
                matched_key = str(exact["key"])
                break
            suggestions.extend(f"{h.get('name')} (key={h.get('key')}, {h.get('country_code')})" for h in hits[:3] if h.get("key"))
        if matched_key:
            keys.append(matched_key)
        else:
            hint = f" — candidates: {', '.join(suggestions[:5])}" if suggestions else " — 0 Meta matches"
            unresolved.append(f"'{name}'{hint}")
    if unresolved:
        raise ValueError(
            "Could not resolve exact Meta geo region(s) via /search?type=adgeolocation: "
            + "; ".join(unresolved)
            + ". Pass exact region names or explicit --region-keys."
        )
    return keys


def resolve_interests_via_meta(
    interest_names: List[str],
    token: str,
    graph_base: str,
    min_audience_size: int = 1000,
) -> List[str]:
    """Look up Meta numeric interest IDs via /search?type=adinterest; requires exact match & non-empty active audience."""
    ids: List[str] = []
    unresolved: List[str] = []
    for name in interest_names:
        resp = request_with_retry(
            "GET",
            f"{graph_base}/search",
            params={"type": "adinterest", "q": name, "access_token": token},
            timeout=20,
        ).json()
        if "error" in resp:
            raise RuntimeError(f"Meta adinterest search failed for '{name}': {resp['error']}")
        hits = resp.get("data") or []

        def _aud_size(h: Dict[str, Any]) -> Optional[int]:
            for k in ("audience_size_upper_bound", "audience_size"):
                if h.get(k) is not None:
                    try:
                        return int(h[k])
                    except (TypeError, ValueError):
                        pass
            return None

        exact_hits = [
            h for h in hits
            if str(h.get("name", "")).strip().lower() == name.strip().lower()
            and h.get("id")
            and (_aud_size(h) is None or _aud_size(h) >= min_audience_size)
        ]
        if exact_hits:
            exact_hits.sort(key=lambda h: _aud_size(h) or 0, reverse=True)
            ids.append(str(exact_hits[0]["id"]))
        else:
            cands = [
                f"{h.get('name')} (id={h.get('id')}, aud={_aud_size(h)})"
                for h in hits[:4]
                if h.get("id") and (_aud_size(h) is None or _aud_size(h) >= min_audience_size)
            ]
            hint = f" — active candidates: {', '.join(cands)}" if cands else " — no active non-empty interest found"
            unresolved.append(f"'{name}'{hint}")
    if unresolved:
        raise ValueError(
            "Could not resolve exact active Meta interest(s) via /search?type=adinterest: "
            + "; ".join(unresolved)
            + ". Pass exact interest names or explicit --interest-ids (or omit --interests for broad targeting)."
        )
    return ids


def upsert_campaign_registry_row(row_dict: Dict[str, Any], csv_path: str = CAMPAIGNS_CSV) -> None:
    """Persist campaign/adset/ad IDs immediately to registry CSV (updating by run_id if present)."""
    headers = [
        "created_at", "run_id", "type", "format", "campaign_name", "objective",
        "optimization_goal", "daily_budget", "currency", "media_summary", "status",
        "meta_product_set_id", "meta_campaign_id", "meta_adset_id", "meta_creative_id", "meta_ad_id",
        "ads_manager_url", "preview_links", "error", "blueprint_file",
    ]
    os.makedirs(os.path.dirname(csv_path) or ".", exist_ok=True)
    rows: List[Dict[str, str]] = []
    if os.path.exists(csv_path):
        with open(csv_path, "r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    updated = False
    for r in rows:
        if r.get("run_id") and r.get("run_id") == str(row_dict.get("run_id", "")):
            r.update({k: str(v) for k, v in row_dict.items()})
            updated = True
            break
    if not updated:
        rows.append({k: str(row_dict.get(k, "")) for k in headers})
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in headers})
        f.flush()
        os.fsync(f.fileno())


def inject_live_product_set_id(
    adset_payload: Dict[str, Any],
    creative_payload: Dict[str, Any],
    product_set_id: str,
    campaign_type: str,
) -> None:
    """Patch a newly created live Meta product_set_id into adset_payload and creative_payload."""
    if not product_set_id or product_set_id.startswith("<"):
        return
    if campaign_type == "PC":
        adset_payload.setdefault("promoted_object", {})["product_set_id"] = product_set_id
    elif campaign_type != "CTWA":
        adset_payload.setdefault("promoted_object", {})["product_set_id"] = product_set_id
    for spec_item in (adset_payload.get("targeting") or {}).get("product_audience_specs") or []:
        if isinstance(spec_item, dict) and str(spec_item.get("product_set_id") or "").startswith("<"):
            spec_item["product_set_id"] = product_set_id
    specs = creative_payload.get("ads") if isinstance(creative_payload.get("ads"), list) else [creative_payload]
    for c_spec in specs:
        if isinstance(c_spec, dict) and str(c_spec.get("product_set_id") or "").startswith("<"):
            c_spec["product_set_id"] = product_set_id


def rollback_created_meta_objects(
    graph_base: str,
    token: str,
    *,
    campaign_id: str = "",
    product_set_id: str = "",
    no_rollback: bool = False,
) -> Tuple[str, List[str]]:
    """Roll back Meta objects created during THIS run (Campaign + Product Set) so nothing is orphaned."""
    targets: List[Tuple[str, str]] = []
    if campaign_id and campaign_id not in {"STAGED_ONLY", "PENDING_TOKEN"}:
        targets.append(("campaign", campaign_id))
    if product_set_id and not product_set_id.startswith("<"):
        targets.append(("product_set", product_set_id))
    if not targets:
        return "FAILED", []
    if no_rollback:
        return "FAILED_ORPHANED_NEEDS_CLEANUP", [f"{kind}:{oid} (--no-rollback)" for kind, oid in targets]

    orphans: List[str] = []
    # Delete campaign first (cascades adset/ads), then product set
    for kind, oid in targets:
        try:
            resp = request_with_retry("DELETE", f"{graph_base}/{oid}", params={"access_token": token}, timeout=20)
            body = {}
            try:
                body = resp.json()
            except Exception:
                body = {}
            if getattr(resp, "status_code", 200) >= 400 or body.get("error"):
                orphans.append(f"{kind}:{oid} ({body.get('error') or getattr(resp, 'status_code', 'err')})")
        except Exception as del_exc:
            orphans.append(f"{kind}:{oid} ({del_exc})")

    if orphans:
        return "FAILED_ORPHANED_NEEDS_CLEANUP", orphans
    return "FAILED_ROLLED_BACK", []


def resolve_landing_url(
    cli_url: str,
    sku_id: str,
    products_data: Dict[str, Any],
    brand_tokens: Dict[str, Any],
) -> str:
    if (cli_url or "").strip():
        return cli_url.strip()
    for p in products_data.get("products", []):
        if str(p.get("handle") or "") == sku_id or str(p.get("id") or "") == sku_id:
            if p.get("product_url"):
                return str(p["product_url"]).strip()
    socials = brand_tokens.get("socials") or {}
    storefront = str(
        socials.get("storefront")
        or socials.get("website")
        or brand_tokens.get("website")
        or socials.get("instagram")
        or brand_tokens.get("instagram")
        or socials.get("facebook")
        or ""
    ).strip()
    return storefront


def build_clean_targeting_spec(
    countries_list: List[str],
    age_min: int,
    age_max: int,
    gender: str,
    placements_key: str,
    strict_audience: bool,
    regions_text: str = "",
    region_keys: str = "",
    interests_text: str = "",
    interest_ids: str = "",
    exclude_purchasers_180d: bool = False,
    excluded_audience_ids: str = "",
    pixel_id: str = "",
    catalog_mode: str = "none",
    retargeting_days: int = 30,
    product_set_id: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """
    Build a strictly valid Meta Graph API targeting spec plus separate human-readable resolution notes.
    Never puts invented keys ('regions_requested', 'flexible_spec_interests_requested') inside targeting.
    """
    geo_locations: Dict[str, Any] = {"countries": countries_list}
    resolution_notes: Dict[str, Any] = {}

    parsed_region_keys = [rk.strip() for rk in (region_keys or "").split(",") if rk.strip()]
    if parsed_region_keys:
        geo_locations["regions"] = [{"key": rk} for rk in parsed_region_keys]

    regions_list = [r.strip() for r in (regions_text or "").split(",") if r.strip()]
    if regions_list:
        resolution_notes["requested_region_names"] = regions_list
        if not parsed_region_keys:
            resolution_notes["region_resolution_hint"] = (
                "Pass Meta numeric --region-keys (from Graph API /search?type=adgeolocation) to restrict delivery to sub-national regions; "
                "until resolved, geo_locations targets the specified country code(s)."
            )
        geo_label = "_".join(r[:3].upper() for r in regions_list)
    else:
        geo_label = "_".join(countries_list)

    placement_cfg = PLACEMENT_PRESETS[placements_key]
    targeting_spec: Dict[str, Any] = {
        "geo_locations": geo_locations,
        "age_min": age_min,
        "age_max": age_max,
        "genders": GENDER_MAP[gender],
        "publisher_platforms": placement_cfg["publisher_platforms"],
        "facebook_positions": placement_cfg["facebook_positions"],
        "instagram_positions": placement_cfg["instagram_positions"],
        "targeting_automation": {"advantage_audience": 0 if strict_audience else 1},
    }

    parsed_interest_ids = [iid.strip() for iid in (interest_ids or "").split(",") if iid.strip()]
    if parsed_interest_ids:
        targeting_spec["flexible_spec"] = [{"interests": [{"id": iid} for iid in parsed_interest_ids]}]

    interests_list = [i.strip() for i in (interests_text or "").split(",") if i.strip()]
    if interests_list:
        resolution_notes["requested_interest_keywords"] = interests_list
        if not parsed_interest_ids:
            resolution_notes["interest_resolution_hint"] = (
                "Pass Meta numeric --interest-ids (from Graph API /search?type=adinterest) to include flexible_spec interests in live API calls."
            )

    parsed_excl_ids = [aid.strip() for aid in (excluded_audience_ids or "").split(",") if aid.strip()]
    if parsed_excl_ids:
        targeting_spec["excluded_custom_audiences"] = [{"id": aid} for aid in parsed_excl_ids]
    if exclude_purchasers_180d:
        resolution_notes["excluded_custom_audiences_blueprint"] = [
            {
                "name": "Website_Purchasers_180d",
                "rule": {"event": "Purchase", "retention_days": 180, "pixel_id": pixel_id or "<META_PIXEL_ID>"},
            },
            {
                "name": "Offline_CRM_And_Website_SHA256_Purchasers",
                "rule": {"customer_file_source": "USER_PROVIDED_ONLY", "hash_format": "SHA256_PHONE_E164"},
            },
        ]
        if not parsed_excl_ids:
            resolution_notes["exclusion_resolution_hint"] = (
                "Pass --excluded-audience-ids <CUSTOM_AUDIENCE_ID,...> to attach live Custom Audience exclusions to the AdSet."
            )

    if catalog_mode == "retargeting":
        lookback_sec = retargeting_days * 86400
        pset_ref = product_set_id or "<META_PRODUCT_SET_ID>"
        targeting_spec["product_audience_specs"] = [
            {
                "product_set_id": pset_ref,
                "inclusions": [
                    {"retention_seconds": lookback_sec, "rule": {"event": {"eq": "ViewContent"}}},
                    {"retention_seconds": lookback_sec, "rule": {"event": {"eq": "AddToCart"}}},
                ],
                "exclusions": [
                    {"retention_seconds": lookback_sec, "rule": {"event": {"eq": "Purchase"}}},
                ],
            }
        ]

    return targeting_spec, resolution_notes, geo_label


def check_store_pricing_gate() -> Dict[str, Any]:
    """Inspect brand/products.json for inverted compare_at_price bugs before launching campaigns."""
    if not studio_paths.PRODUCTS_JSON.exists():
        return {"checked": False, "pricing_bugs_count": 0, "bugs": []}
    with open(studio_paths.PRODUCTS_JSON, "r", encoding="utf-8") as f:
        pdata = json.load(f)
    bugs = pdata.get("pricing_bugs", [])
    return {
        "checked": True,
        "pricing_bugs_count": int(pdata.get("pricing_bugs_count", len(bugs))),
        "bugs": bugs[:15],
    }


def validate_no_price_mention(texts: Dict[str, str]) -> None:
    """Ensure no price strings or currency figures appear in ad copy when --no-price-mention is set."""
    price_re = re.compile(r"(?:₹|\$|€|£|\bRs\.?\s*\d+|\bINR\s*\d+|\bUSD\s*\d+|\bEUR\s*\d+|\bGBP\s*\d+|\bMRP\b)", re.I)
    violations = []
    for label, txt in texts.items():
        if txt and price_re.search(str(txt)):
            violations.append(f"{label}: '{txt}'")
    if violations:
        raise ValueError(
            "Zero-Price-Mention violation (--no-price-mention is enabled, but price strings were found): "
            + "; ".join(violations)
        )


def build_carousel_cards(args: argparse.Namespace, default_cta: str, landing_url: str) -> List[Dict[str, Any]]:
    """Build 2 to 10 carousel cards without introducing hardcoded example-brand.com links when a real landing_url is set."""
    cards: List[Dict[str, Any]] = []

    if args.carousel_json:
        if os.path.exists(args.carousel_json):
            with open(args.carousel_json, "r", encoding="utf-8") as f:
                raw_cards = json.load(f)
        else:
            raw_cards = json.loads(args.carousel_json)
        for idx, c in enumerate(raw_cards, 1):
            m_path = c.get("media_path", args.media_path)
            c_link = c.get("link") or landing_url
            cards.append(
                {
                    "card_index": idx,
                    "media_type": "VIDEO" if is_video_file(m_path) else "IMAGE",
                    "local_media_path": m_path,
                    "name": c.get("headline", f"{args.headline} ({idx})"),
                    "description": c.get("description", args.description),
                    "link": c_link,
                    "call_to_action": {"type": c.get("cta_type", default_cta), "value": {"link": c_link}},
                }
            )
    elif args.carousel_media:
        media_list = [m.strip() for m in args.carousel_media.split(",") if m.strip()]
        headlines = [h.strip() for h in args.carousel_headlines.split("|")] if args.carousel_headlines else []
        descriptions = [d.strip() for d in args.carousel_descriptions.split("|")] if args.carousel_descriptions else []
        links = [l.strip() for l in args.carousel_links.split("|")] if args.carousel_links else []

        for idx, m_path in enumerate(media_list):
            card_link = links[idx] if idx < len(links) and links[idx] else landing_url
            cards.append(
                {
                    "card_index": idx + 1,
                    "media_type": "VIDEO" if is_video_file(m_path) else "IMAGE",
                    "local_media_path": m_path,
                    "name": headlines[idx] if idx < len(headlines) else f"{args.headline} — Card {idx + 1}",
                    "description": descriptions[idx] if idx < len(descriptions) else args.description,
                    "link": card_link,
                    "call_to_action": {"type": default_cta, "value": {"link": card_link}},
                }
            )
    else:
        default_slides: List[Dict[str, str]] = []
        if studio_paths.PRODUCTS_JSON.exists():
            try:
                with open(studio_paths.PRODUCTS_JSON, "r", encoding="utf-8") as f:
                    prods = json.load(f).get("products", [])
                for idx, p in enumerate(prods[:5]):
                    if p.get("is_duplicate_listing"):
                        continue
                    title = p.get("title") or p.get("name") or f"Product {idx + 1}"
                    handle = p.get("handle") or p.get("id") or f"product-{idx + 1}"
                    p_url = str(p.get("product_url") or "").strip()
                    # Prefer explicit CLI landing_url domain if product_url in template is still a placeholder
                    if not p_url or (check_placeholder_value(p_url, field_name="product_url", expect_url=True) and not check_placeholder_value(landing_url, field_name="landing_url", expect_url=True)):
                        base_root = landing_url.split("/products/")[0].split("/collections/")[0].rstrip("/")
                        p_url = f"{base_root}/products/{handle}"
                    media_img = (
                        args.media_path
                        if idx % 2 == 0
                        else "outputs/example_campaign/design_3_trend_ritual.png"
                    )
                    default_slides.append(
                        {
                            "media_path": media_img,
                            "headline": title,
                            "description": (p.get("product_type") or "Clean Everyday Essential") + " | No Artificial Fillers",
                            "link": p_url,
                        }
                    )
            except Exception:
                default_slides = []

        if len(default_slides) < 2:
            default_slides = [
                {
                    "media_path": "outputs/example_campaign/design_1_standard.png",
                    "headline": "Complete Daily Care Routine",
                    "description": "Clean Actives | Everyday Safe Formula",
                    "link": landing_url,
                },
                {
                    "media_path": "outputs/example_campaign/design_2_trend_mistake.png",
                    "headline": "Step 1: Core Formula",
                    "description": "Deep Nourishment & Targeted Support",
                    "link": landing_url,
                },
                {
                    "media_path": "outputs/example_campaign/design_3_trend_ritual.png",
                    "headline": "Step 2: Daily Cleanser",
                    "description": "Gentle Daily Cleanser & Balance",
                    "link": landing_url,
                },
            ]

        for idx, s in enumerate(default_slides[:10], 1):
            c_link = s.get("link") or landing_url
            cards.append(
                {
                    "card_index": idx,
                    "media_type": "VIDEO" if is_video_file(s["media_path"]) else "IMAGE",
                    "local_media_path": s["media_path"],
                    "name": s["headline"],
                    "description": s["description"],
                    "link": c_link,
                    "call_to_action": {"type": default_cta, "value": {"link": c_link}},
                }
            )

    if len(cards) < 2 or len(cards) > 10:
        raise ValueError(f"Meta Carousel Ads require between 2 and 10 cards (got {len(cards)}).")

    return cards


def build_single_creative_payload(
    campaign_name: str,
    ad_format: str,
    args: argparse.Namespace,
    spec: Dict[str, str],
    landing_url: str,
    page_id: str,
    ig_user_id: str,
    product_set_id: str,
    catalog_mode: str,
    ref_suffix: str = "",
) -> Tuple[Dict[str, Any], str, List[str]]:
    """Build a single Ad Creative payload and return (payload, summary, urls_used)."""
    is_ctwa = args.type == "CTWA"
    url_tags = args.url_tags if not is_ctwa else ""
    ref_code = f"{args.wa_ref_code}{ref_suffix}" if is_ctwa else ""
    icebreakers = [i.strip() for i in args.wa_icebreakers.split("|") if i.strip()] if is_ctwa else []
    wa_autofill_message = f"{args.wa_greeting} [Ref: {ref_code}]" if is_ctwa else ""

    ctwa_greeting_spec = (
        {
            "destination": "WHATSAPP",
            "prefilled_greeting": wa_autofill_message,
            "icebreakers": icebreakers[:3],
            "ref_code": ref_code,
        }
        if is_ctwa
        else None
    )

    if ad_format == "catalog":
        payload = {
            "name": f"{campaign_name}_Dynamic_Catalog_Creative",
            "format": "CATALOG",
            "product_set_id": product_set_id or "<META_PRODUCT_SET_ID>",
            "catalog_mode": catalog_mode,
            "url_tags": url_tags,
            "object_story_spec": {
                "page_id": page_id or "<FB_PAGE_ID>",
                "instagram_user_id": ig_user_id or "<IG_USER_ID>",
                "template_data": {
                    "link": landing_url,
                    "message": args.primary_text,
                    "name": "{{product.name}}",
                    "description": "" if args.no_price_mention else "{{product.current_price}}",
                    "multi_share_end_card": False,
                    "call_to_action": {"type": spec["cta_type"], "value": {"link": landing_url}},
                },
            },
        }
        return payload, f"CATALOG({catalog_mode}): set={product_set_id or 'ALL'}", [landing_url]

    if ad_format == "carousel":
        cards = build_carousel_cards(args, spec["cta_type"], landing_url)
        child_attachments = []
        urls_used = [landing_url]
        for c in cards:
            urls_used.append(c["link"])
            attachment: Dict[str, Any] = {
                "link": c["link"],
                "name": c["name"],
                "description": c["description"],
                "call_to_action": c["call_to_action"],
                "local_media_path": c["local_media_path"],
                "media_type": c["media_type"],
            }
            if c["media_type"] == "VIDEO":
                attachment["video_id"] = "<UPLOADED_VIDEO_ID>"
            else:
                attachment["image_hash"] = "<UPLOADED_IMAGE_HASH>"
            child_attachments.append(attachment)

        payload = {
            "name": f"{campaign_name}_Ad_Carousel_{len(cards)}Cards",
            "format": "CAROUSEL",
            "card_count": len(cards),
            "url_tags": url_tags,
            "whatsapp_conversation_spec": ctwa_greeting_spec,
            "object_story_spec": {
                "page_id": page_id or "<FB_PAGE_ID>",
                "instagram_user_id": ig_user_id or "<IG_USER_ID>",
                "link_data": {
                    "link": landing_url,
                    "message": args.primary_text,
                    "child_attachments": child_attachments,
                    "multi_share_optimized": not args.lock_card_order,
                    "multi_share_end_card": False,
                    "call_to_action": {"type": spec["cta_type"]},
                },
            },
        }
        return payload, f"CAROUSEL({len(cards)} cards)", urls_used

    if ad_format == "video":
        vpath = args.video_media_path if args.ad_pack == "unified_3ad" else args.media_path
        payload = {
            "name": f"{campaign_name}_Ad_Video_Reel",
            "format": "VIDEO",
            "local_media_path": vpath,
            "url_tags": url_tags,
            "whatsapp_conversation_spec": ctwa_greeting_spec,
            "object_story_spec": {
                "page_id": page_id or "<FB_PAGE_ID>",
                "instagram_user_id": ig_user_id or "<IG_USER_ID>",
                "video_data": {
                    "video_id": "<UPLOADED_VIDEO_ID>",
                    "message": args.primary_text,
                    "title": args.headline,
                    "link_description": args.description,
                    "call_to_action": {
                        "type": spec["cta_type"],
                        "value": {"link": landing_url},
                    },
                },
            },
        }
        return payload, f"VIDEO: {vpath}", [landing_url]

    spath = args.static_media_path if args.ad_pack == "unified_3ad" else args.media_path
    payload = {
        "name": f"{campaign_name}_Ad_Static_Hero",
        "format": "STATIC",
        "local_media_path": spath,
        "url_tags": url_tags,
        "whatsapp_conversation_spec": ctwa_greeting_spec,
        "object_story_spec": {
            "page_id": page_id or "<FB_PAGE_ID>",
            "instagram_user_id": ig_user_id or "<IG_USER_ID>",
            "link_data": {
                "image_hash": "<UPLOADED_IMAGE_HASH>",
                "link": landing_url,
                "message": args.primary_text,
                "name": args.headline,
                "description": args.description,
                "call_to_action": {"type": spec["cta_type"]},
            },
        },
    }
    return payload, f"STATIC: {spath}", [landing_url]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Official Meta Marketing API Campaign Builder (PAUSED review mode with compliance, URL, and country gates)."
    )
    parser.add_argument("--type", required=True, choices=["CTWA", "RC", "VC", "LC", "PC"])
    parser.add_argument("--ad-pack", default="single", choices=["single", "unified_3ad"])
    parser.add_argument("--format", default="static", choices=["static", "video", "carousel", "catalog"])
    parser.add_argument("--sku-id", default="", help="Optional SKU handle from brand/products.json (omit for brand-awareness / non-product campaigns)")
    parser.add_argument("--product-name", default="", help="Product or campaign subject name (defaults to brand name for brand-awareness campaigns)")
    parser.add_argument("--daily-budget", "--daily-budget-inr", dest="daily_budget", type=float, default=0.0, help="Daily budget in major currency units decided by CEO/Strategist (REQUIRED — no silent default)")
    parser.add_argument("--currency", default="", help="Explicit ISO-4217 spend currency (e.g. INR, USD, GBP — REQUIRED unless set at onboarding)")
    parser.add_argument("--media-path", default="")
    parser.add_argument("--video-media-path", default="")
    parser.add_argument("--video-thumb-path", default="", help="Optional thumbnail image path for Video AdCreative")
    parser.add_argument("--static-media-path", default="")
    parser.add_argument("--headline", default="", help="Ad headline (required for live push)")
    parser.add_argument("--primary-text", default="", help="Primary ad text (required for live push)")
    parser.add_argument("--description", default="", help="Link description")
    parser.add_argument("--landing-url", default="", help="Destination URL (required for website objectives LC/PC; optional for CTWA WhatsApp-only campaigns)")

    # Tracking, WhatsApp CTWA & Zero-Price-Mention arguments
    parser.add_argument("--no-price-mention", action="store_true")
    parser.add_argument("--url-tags", default="utm_source=meta&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}")
    parser.add_argument("--wa-ref-code", default="WA")
    parser.add_argument("--wa-greeting", default="", help="WhatsApp greeting text for CTWA ads (required when --type CTWA)")
    parser.add_argument("--wa-icebreakers", default="", help="Optional '|'-separated WhatsApp icebreaker buttons for CTWA ads")
    parser.add_argument("--conversion-event", default="PURCHASE", choices=["PURCHASE", "VIEW_CONTENT", "ADD_TO_CART", "INITIATE_CHECKOUT"])

    # Catalog & API Staging controls
    parser.add_argument("--catalog-id", default="")
    parser.add_argument("--product-set-id", default="")
    parser.add_argument("--product-set-skus", default="")
    parser.add_argument("--product-set-name", default="")
    parser.add_argument("--catalog-mode", default="none", choices=["none", "prospecting", "retargeting"])
    parser.add_argument("--retargeting-days", type=int, default=30)
    parser.add_argument("--stage-only", action="store_true", help="Save blueprint and registry locally without calling Meta Graph API")
    parser.add_argument("--push-adset", action="store_true", help="Also create the PAUSED AdSet on Meta after creating the PAUSED Campaign")
    parser.add_argument("--push-full-paused", action="store_true", help="Create full PAUSED Campaign -> AdSet -> Creative -> Ad flow on Meta")
    parser.add_argument("--no-rollback", action="store_true", help="Keep orphaned campaign flagged instead of deleting it on downstream error")
    parser.add_argument("--run-id", default="", help="Unique idempotency run ID embedded in campaign name")
    parser.add_argument("--ignore-pricing-bugs", action="store_true")

    # Human-signed compliance waiver ID (AI cannot self-waive) (#6)
    parser.add_argument("--waiver-approval-id", default="", help="Human-approved record ID in ops/approvals.csv for needs_evidence claims")

    # Carousel arguments
    parser.add_argument("--carousel-media", default="")
    parser.add_argument("--carousel-headlines", default="")
    parser.add_argument("--carousel-descriptions", default="")
    parser.add_argument("--carousel-links", default="")
    parser.add_argument("--carousel-json", default="")
    parser.add_argument("--lock-card-order", action="store_true")

    # Audience, Geography (no silent US default!), Placement & Exclusion arguments
    parser.add_argument("--countries", default="", help="Comma-separated ISO-2 country codes (e.g. IN or US). Required unless configured in brand_tokens.json or .env")
    parser.add_argument("--regions", default="", help="Human-readable state/region names stored in blueprint notes")
    parser.add_argument("--region-keys", default="", help="Comma-separated Meta numeric geo region keys for live AdSet geo_locations.regions")
    parser.add_argument("--age-min", type=int, default=18)
    parser.add_argument("--age-max", type=int, default=65)
    parser.add_argument("--gender", default="all", choices=["all", "women", "men"])
    parser.add_argument("--placements", default="open_all_with_stories", choices=list(PLACEMENT_PRESETS.keys()))
    parser.add_argument("--exclude-purchasers-180d", action="store_true")
    parser.add_argument("--excluded-audience-ids", default="", help="Comma-separated Meta Custom Audience IDs to exclude")
    parser.add_argument("--interests", default="", help="Human-readable interest keywords stored in blueprint notes")
    parser.add_argument("--interest-ids", default="", help="Comma-separated Meta numeric interest IDs for live AdSet flexible_spec")
    parser.add_argument("--strict-audience", action="store_true")

    args = parser.parse_args()
    env = load_env()
    brand_tokens = load_json_if_exists(str(studio_paths.BRAND_TOKENS_JSON))
    products_data = load_json_if_exists(str(studio_paths.PRODUCTS_JSON))
    graph_base = meta_graph_url(env)

    # Gate 1: Target Countries, Explicit Currency & CEO/Strategist Budget Cap (zero silent defaults) (#4, #8)
    countries_list = resolve_target_countries(args.countries, brand_tokens, env)
    spend_currency = resolve_spend_currency(args.currency, brand_tokens, env)
    if args.daily_budget <= 0:
        raise ValueError(f"--daily-budget is required in {spend_currency} and must be > 0 (no silent budget default).")
    budget_cap, cap_source = resolve_budget_cap(brand_tokens, spend_currency)
    if budget_cap is not None and args.daily_budget > budget_cap:
        raise ValueError(
            f"Daily budget {args.daily_budget} {spend_currency} exceeds CEO/Strategist cap ({cap_source})."
        )
    if budget_cap is None:
        print(f"[BUDGET NOTICE] No global cap in ops/goals.md or brand_tokens.json; using CEO/Strategist campaign budget: {args.daily_budget} {spend_currency}/day.")

    if not args.sku_id:
        args.sku_id = "brand-awareness"
    if not args.product_name:
        sku_match = next(
            (p for p in products_data.get("products", []) if str(p.get("handle") or "") == args.sku_id or str(p.get("id") or "") == args.sku_id),
            None,
        )
        args.product_name = str((sku_match or {}).get("title") or brand_tokens.get("brand_name") or "").strip()
        if not args.product_name or args.product_name in {"Your Brand", "Hero Product A"}:
            if not args.stage_only:
                raise ValueError("--product-name (or a configured brand_name / SKU) is required for live Meta campaign creation.")
            args.product_name = "Brand_Campaign"

    if args.type == "CTWA" and not args.wa_greeting and not args.stage_only:
        raise ValueError("--wa-greeting is required for live CTWA (Click-to-WhatsApp) campaigns (no hardcoded skincare greeting).")

    if not args.headline or not args.primary_text:
        if not args.stage_only:
            raise ValueError("--headline and --primary-text are required for live Meta campaign creation (no risky default ad copy).")
        args.headline = args.headline or f"{args.product_name}"
        args.primary_text = args.primary_text or f"Discover {args.product_name}."
        args.description = args.description or ""

    # Gate 2: Resolve Landing URL (website required ONLY for LC/PC; optional for CTWA/RC/VC social-only brands!)
    landing_url = resolve_landing_url(args.landing_url, args.sku_id, products_data, brand_tokens) if (args.type != "CTWA" or args.landing_url) else ""
    if args.type in {"LC", "PC"} and not landing_url and not args.stage_only:
        raise ValueError(f"--landing-url (or a configured brand website) is required for {args.type} website campaigns.")

    # Gate 3: Store Pricing Gate
    pricing_gate = check_store_pricing_gate()
    if pricing_gate["pricing_bugs_count"] > 0:
        print(
            f"[PRE-FLIGHT GATE WARNING] brand/products.json reports {pricing_gate['pricing_bugs_count']} "
            "inverted compare_at_price SKU(s) on Shopify! Fix prices in Shopify Admin and run "
            "'shopify_connector.py --action sync-catalog' before activating ads."
        )
        if not args.stage_only and not args.ignore_pricing_bugs:
            raise RuntimeError(
                f"Blocked live Meta API creation because {pricing_gate['pricing_bugs_count']} Shopify SKU(s) have "
                "inverted compare_at_price bugs. Pass --stage-only to stage locally, or fix Shopify prices first."
            )

    # Gate 4: Zero-Price-Mention Rule (optional)
    texts_to_check = {
        "headline": args.headline,
        "primary_text": args.primary_text,
        "description": args.description,
        "wa_greeting": args.wa_greeting if args.type == "CTWA" else "",
        "wa_icebreakers": args.wa_icebreakers if args.type == "CTWA" else "",
        "carousel_headlines": args.carousel_headlines,
        "carousel_descriptions": args.carousel_descriptions,
    }
    if args.no_price_mention:
        validate_no_price_mention(texts_to_check)

    # Gate 5: Deterministic Ad Copy Compliance Check (requires explicit category on live push; human waiver only) (#6)
    combined_copy = [v for v in texts_to_check.values() if v]
    compliance_report = assert_copy_compliant(
        combined_copy,
        context=f"Meta Ads ({args.type})",
        sku_id=args.sku_id,
        require_category=(not args.stage_only),
        waiver_approval_id=args.waiver_approval_id,
    )

    spec = CAMPAIGN_TYPE_MAP[args.type]
    token = env.get("META_ACCESS_TOKEN", "")
    ad_account_id = env.get("META_AD_ACCOUNT_ID", "")
    page_id = env.get("FB_PAGE_ID", "")
    ig_user_id = env.get("IG_USER_ID", "")
    pixel_id = env.get("META_PIXEL_ID", "")

    ad_format = args.format
    if args.ad_pack == "unified_3ad":
        ad_format = "unified_3ad"
    else:
        if ad_format == "static" and is_video_file(args.media_path) and not args.carousel_media and not args.carousel_json:
            ad_format = "video"
        if (args.carousel_media or args.carousel_json) and ad_format == "static":
            ad_format = "carousel"

    catalog_mode = args.catalog_mode
    if ad_format == "catalog" and catalog_mode == "none":
        catalog_mode = "prospecting"
    use_catalog = (ad_format == "catalog") or (catalog_mode != "none") or bool(args.product_set_id) or bool(args.product_set_skus)

    catalog_id = args.catalog_id or env.get("META_CATALOG_ID", "")
    has_live_creds = bool(token and not token.startswith("YOUR_") and ad_account_id and not ad_account_id.startswith("act_YOUR"))
    if use_catalog and not catalog_id and has_live_creds:
        try:
            catalog_id = discover_catalog_id(token, env, "")
        except Exception:
            catalog_id = ""
    catalog_id = catalog_id or "<META_CATALOG_ID>"

    prefix = env.get("CAMPAIGN_PREFIX", "BMS")
    now_utc = datetime.now(timezone.utc)
    staged_product_set = None
    product_set_id = args.product_set_id
    needs_live_product_set_create = False
    if args.product_set_skus and not product_set_id:
        gids, matched, missing = resolve_sku_group_ids(args.product_set_skus)
        if missing:
            raise KeyError(f"Unrecognized SKUs in --product-set-skus: {missing}")
        set_name = args.product_set_name or f"{prefix}_Set_{args.sku_id}_{now_utc.strftime('%Y%m%d')}"
        staged_product_set = {"name": set_name, "matched_skus": matched, "filter": build_product_set_filter(gids)}
        # Defer live POST /{catalog_id}/product_sets until AFTER all pre-flight checks & inside the rollback try-block!
        product_set_id = f"<STAGED_PRODUCT_SET:{set_name}>"
        needs_live_product_set_create = bool(not args.stage_only and has_live_creds and not catalog_id.startswith("<"))

    studio_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = (args.run_id or f"R{now_utc.strftime('%Y%m%d%H%M%S')}").strip()
    campaign_name = f"{prefix}_{args.type}_{ad_format.upper()}_{args.product_name.replace(' ', '_')}_{run_id}"
    budget_minor, currency_offset = convert_budget_to_minor_units(args.daily_budget, spend_currency)
    print(f"[BUDGET] {args.daily_budget:g} {spend_currency} -> {budget_minor} minor units (Meta currency offset={currency_offset})")

    # Resolve regions & interests via Meta Search API on live push instead of silently dropping (#8)
    resolved_region_keys = args.region_keys
    if not args.stage_only and has_live_creds and args.regions and not resolved_region_keys:
        r_names = [r.strip() for r in args.regions.split(",") if r.strip()]
        resolved_region_keys = ",".join(resolve_regions_via_meta(r_names, countries_list, token, graph_base))

    resolved_interest_ids = args.interest_ids
    if not args.stage_only and has_live_creds and args.interests and not resolved_interest_ids:
        i_names = [i.strip() for i in args.interests.split(",") if i.strip()]
        resolved_interest_ids = ",".join(resolve_interests_via_meta(i_names, token, graph_base))

    # Build clean Meta targeting spec + resolution notes (#8)
    targeting_spec, targeting_resolution_notes, geo_label = build_clean_targeting_spec(
        countries_list=countries_list,
        age_min=args.age_min,
        age_max=args.age_max,
        gender=args.gender,
        placements_key=args.placements,
        strict_audience=args.strict_audience,
        regions_text=args.regions,
        region_keys=resolved_region_keys,
        interests_text=args.interests,
        interest_ids=resolved_interest_ids,
        exclude_purchasers_180d=args.exclude_purchasers_180d,
        excluded_audience_ids=args.excluded_audience_ids,
        pixel_id=pixel_id,
        catalog_mode=catalog_mode,
        retargeting_days=args.retargeting_days,
        product_set_id=product_set_id,
    )

    adset_payload: Dict[str, Any] = {
        "name": f"{campaign_name}_AdSet_{geo_label}_{args.gender.upper()}_{args.age_min}_{args.age_max}",
        "daily_budget": budget_minor,
        "destination_type": spec.get("destination_type", "WEBSITE"),
        "billing_event": spec["billing_event"],
        "optimization_goal": spec["optimization_goal"],
        "status": "PAUSED",
        "targeting": targeting_spec,
    }

    if args.type == "CTWA":
        adset_payload["promoted_object"] = {"page_id": page_id or "<FB_PAGE_ID>"}
    elif args.type == "PC":
        adset_promoted: Dict[str, Any] = {
            "pixel_id": pixel_id or "<META_PIXEL_ID>",
            "custom_event_type": args.conversion_event,
        }
        if product_set_id and not product_set_id.startswith("<"):
            adset_promoted["product_set_id"] = product_set_id
        adset_payload["promoted_object"] = adset_promoted
    elif product_set_id and not product_set_id.startswith("<"):
        adset_payload["promoted_object"] = {"product_set_id": product_set_id}

    # Build Creative Payload(s)
    all_urls_used: List[str] = []
    if args.ad_pack == "unified_3ad":
        c_car, s_car, u_car = build_single_creative_payload(
            campaign_name, "carousel", args, spec, landing_url, page_id, ig_user_id, product_set_id, catalog_mode, ref_suffix="-C1"
        )
        c_vid, s_vid, u_vid = build_single_creative_payload(
            campaign_name, "video", args, spec, landing_url, page_id, ig_user_id, product_set_id, catalog_mode, ref_suffix="-V1"
        )
        c_sta, s_sta, u_sta = build_single_creative_payload(
            campaign_name, "static", args, spec, landing_url, page_id, ig_user_id, product_set_id, catalog_mode, ref_suffix="-S1"
        )
        all_urls_used.extend(u_car + u_vid + u_sta)
        creative_payload: Dict[str, Any] = {
            "ad_pack_mode": "UNIFIED_3_AD_PACK_IN_1_ADSET",
            "no_price_mention": bool(args.no_price_mention),
            "ads": [c_car, c_vid, c_sta],
        }
        media_summary = f"UNIFIED_3AD: {s_car} | {s_vid} | {s_sta}"
    else:
        creative_payload, media_summary, u_single = build_single_creative_payload(
            campaign_name, ad_format, args, spec, landing_url, page_id, ig_user_id, product_set_id, catalog_mode, ref_suffix="-A1"
        )
        all_urls_used.extend(u_single)

    # Gate 6: Placeholder URL / Token Guard (#7)
    placeholder_warnings: List[str] = []
    for idx, u in enumerate(sorted(set(all_urls_used))):
        if args.type != "CTWA" or u:
            issues = check_placeholder_value(u, field_name=f"url[{idx}]", expect_url=True)
            placeholder_warnings.extend(issues)

    if not args.stage_only:
        for idx, u in enumerate(sorted(set(all_urls_used))):
            if args.type in {"LC", "PC"} or u:
                assert_not_placeholder(u, field_name=f"landing_or_card_url[{idx}]", expect_url=True)
        assert_not_placeholder(args.headline, field_name="headline", expect_url=False)
        assert_not_placeholder(args.primary_text, field_name="primary_text", expect_url=False)

    campaign_payload: Dict[str, Any] = {
        "name": campaign_name,
        "objective": spec["objective"],
        "status": "PAUSED",
        "special_ad_categories": [],
    }
    if use_catalog:
        campaign_payload["promoted_object"] = {"product_catalog_id": catalog_id}

    # Step 7: Immediate per-object ID persistence + ALL-format full paused push + preview links + rollback (#4, #11)
    studio_paths.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    bp_path = str(studio_paths.OUTPUTS_DIR / f"meta_{args.type.lower()}_{ad_format.lower()}_{args.sku_id}_blueprint.json")
    meta_campaign_id = "STAGED_ONLY"
    meta_adset_id = ""
    created_product_set_id = ""
    created_product_set_this_run = False
    created_campaign_this_run = False
    created_creative_ids: List[str] = []
    created_ad_ids: List[str] = []
    preview_bundle: Dict[str, Any] = {"ads_manager_url": "", "shareable_links": [], "preview_html_path": "", "ad_previews": []}
    registry_status = "PAUSED_BLUEPRINT"
    error_note = ""
    api_execution: Dict[str, Any] = {
        "run_id": run_id,
        "currency": spend_currency,
        "daily_budget_major": args.daily_budget,
        "currency_offset": currency_offset,
        "daily_budget_minor": budget_minor,
        "budget_cap_source": cap_source,
        "graph_api_base": graph_base,
        "objects_created_on_meta": [],
        "objects_staged_locally_in_blueprint": ["campaign_payload", "adset_payload", "creative_payload"],
    }

    def _sync_registry(status_val: str, err: str = "") -> None:
        upsert_campaign_registry_row(
            {
                "created_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "run_id": run_id,
                "type": args.type,
                "format": ad_format.upper(),
                "campaign_name": campaign_name,
                "objective": spec["objective"],
                "optimization_goal": spec["optimization_goal"],
                "daily_budget": args.daily_budget,
                "currency": spend_currency,
                "media_summary": media_summary,
                "status": status_val,
                "meta_product_set_id": created_product_set_id or (product_set_id if product_set_id and not product_set_id.startswith("<") else ""),
                "meta_campaign_id": meta_campaign_id,
                "meta_adset_id": meta_adset_id,
                "meta_creative_id": ",".join(created_creative_ids),
                "meta_ad_id": ",".join(created_ad_ids),
                "ads_manager_url": preview_bundle.get("ads_manager_url", ""),
                "preview_links": " | ".join(preview_bundle.get("shareable_links", [])),
                "error": err,
                "blueprint_file": bp_path,
            }
        )

    if args.stage_only:
        meta_campaign_id = "STAGED_ONLY"
        _sync_registry("PAUSED_BLUEPRINT")
        print("[INFO] --stage-only set: saved PAUSED API blueprint locally (zero Meta API calls made).")
    elif has_live_creds:
        try:
            # Verify Meta Ad Account billing currency matches explicit user currency before creating ANY Meta object!
            acct_cur = verify_meta_account_currency(ad_account_id, token, spend_currency, graph_base)
            api_execution["verified_meta_account_currency"] = acct_cur

            # Create Product Set INSIDE rollback-protected block AFTER all pre-flight checks succeed (#20: idempotent reuse!)
            created_product_set_this_run = False
            if needs_live_product_set_create and staged_product_set is not None:
                existing_ps_list = request_with_retry(
                    "GET",
                    f"{graph_base}/{catalog_id}/product_sets",
                    params={"fields": "id,name", "limit": 100, "access_token": token},
                    timeout=20,
                ).json().get("data", [])
                reused_ps = next((x for x in existing_ps_list if x.get("name") == staged_product_set["name"] and x.get("id")), None)
                if reused_ps:
                    created_product_set_id = str(reused_ps["id"])
                    created_product_set_this_run = False
                    print(f"[IDEMPOTENCY] Reusing existing Product Set '{staged_product_set['name']}' -> {created_product_set_id}")
                else:
                    try:
                        ps_resp = request_with_retry(
                            "POST",
                            f"{graph_base}/{catalog_id}/product_sets",
                            data={"name": staged_product_set["name"], "filter": json.dumps(staged_product_set["filter"]), "access_token": token},
                            timeout=20,
                        )
                        ps_res = ps_resp.json()
                        if not ps_res.get("id"):
                            raise RuntimeError(f"Meta Product Set creation failed: {ps_res}")
                        created_product_set_id = str(ps_res["id"])
                    except AmbiguousDeliveryError:
                        # Only reconcile against names that did NOT exist before this POST
                        ps_list = request_with_retry(
                            "GET",
                            f"{graph_base}/{catalog_id}/product_sets",
                            params={"fields": "id,name", "limit": 100, "access_token": token},
                            timeout=20,
                        ).json().get("data", [])
                        hit_ps = next((x for x in ps_list if x.get("name") == staged_product_set["name"] and x.get("id")), None)
                        if not hit_ps:
                            raise
                        created_product_set_id = str(hit_ps["id"])
                        print(f"[RECONCILED] Found Product Set created before drop -> {created_product_set_id}")
                    created_product_set_this_run = True
                product_set_id = created_product_set_id
                staged_product_set["created_id"] = created_product_set_id
                inject_live_product_set_id(adset_payload, creative_payload, created_product_set_id, args.type)
                api_execution["meta_product_set_id"] = created_product_set_id
                api_execution["objects_created_on_meta"].append(f"ProductSet ({created_product_set_id})")
                _sync_registry("PAUSED_PRODUCT_SET_CREATED")
                print(f"[API] Active Product Set '{staged_product_set['name']}' -> {created_product_set_id}")

            # Idempotency check: look for existing campaign with this run_id before creating (#New B)
            existing_camps = request_with_retry(
                "GET",
                f"{graph_base}/{ad_account_id}/campaigns",
                params={"fields": "id,name", "filtering": json.dumps([{"field": "name", "operator": "EQUAL", "value": campaign_name}]), "access_token": token},
                timeout=20,
            ).json().get("data", [])
            if existing_camps:
                meta_campaign_id = str(existing_camps[0]["id"])
                print(f"[IDEMPOTENCY] Found existing Campaign for run_id={run_id} -> {meta_campaign_id}")
            else:
                req_data = {
                    "name": campaign_name,
                    "objective": spec["objective"],
                    "status": "PAUSED",
                    "special_ad_categories": "[]",
                    "is_adset_budget_sharing_enabled": "false",
                    "access_token": token,
                }
                if use_catalog and not catalog_id.startswith("<"):
                    req_data["promoted_object"] = json.dumps({"product_catalog_id": catalog_id})
                try:
                    r_camp = request_with_retry("POST", f"{graph_base}/{ad_account_id}/campaigns", data=req_data, timeout=25).json()
                    if not r_camp.get("id"):
                        raise RuntimeError(f"Meta Campaign creation failed: {r_camp}")
                    meta_campaign_id = str(r_camp["id"])
                except AmbiguousDeliveryError:
                    # Read-only double-check whether Meta created the Campaign before connection dropped (#6)
                    rec_camps = request_with_retry(
                        "GET",
                        f"{graph_base}/{ad_account_id}/campaigns",
                        params={"fields": "id,name", "filtering": json.dumps([{"field": "name", "operator": "EQUAL", "value": campaign_name}]), "access_token": token},
                        timeout=20,
                    ).json().get("data", [])
                    if not rec_camps or not rec_camps[0].get("id"):
                        raise
                    meta_campaign_id = str(rec_camps[0]["id"])
                    print(f"[RECONCILED] Found Campaign created before drop -> {meta_campaign_id}")
                created_campaign_this_run = True

            registry_status = "PAUSED_CAMPAIGN_CREATED"
            api_execution["meta_campaign_id"] = meta_campaign_id
            api_execution["objects_created_on_meta"].append("Campaign (PAUSED)")
            _sync_registry(registry_status)  # Persist Campaign ID immediately BEFORE any further API call! (#11)
            preview_bundle = fetch_ad_preview_and_links(ad_account_id, meta_campaign_id, [], token, graph_base, run_id=run_id)
            _sync_registry(registry_status)
            print(f"[API] Saved PAUSED Meta Campaign ID -> {meta_campaign_id}")

            if args.push_adset or args.push_full_paused:
                if "<" in json.dumps(adset_payload.get("promoted_object", {})):
                    raise RuntimeError(f"Unresolved placeholder IDs in promoted_object: {adset_payload.get('promoted_object')}")
                # Idempotency check: reuse existing AdSet with same name under this Campaign (#20)
                existing_adsets = request_with_retry(
                    "GET",
                    f"{graph_base}/{meta_campaign_id}/adsets",
                    params={"fields": "id,name", "limit": 50, "access_token": token},
                    timeout=20,
                ).json().get("data", [])
                reused_adset = next((a for a in existing_adsets if a.get("name") == adset_payload["name"] and a.get("id")), None)
                if reused_adset:
                    meta_adset_id = str(reused_adset["id"])
                    print(f"[IDEMPOTENCY] Reusing existing AdSet '{adset_payload['name']}' -> {meta_adset_id}")
                else:
                    adset_req = {
                        "name": adset_payload["name"],
                        "campaign_id": meta_campaign_id,
                        "daily_budget": str(adset_payload["daily_budget"]),
                        "destination_type": adset_payload["destination_type"],
                        "billing_event": adset_payload["billing_event"],
                        "optimization_goal": adset_payload["optimization_goal"],
                        "targeting": json.dumps(adset_payload["targeting"]),
                        "status": "PAUSED",
                        "access_token": token,
                    }
                    if "promoted_object" in adset_payload:
                        adset_req["promoted_object"] = json.dumps(adset_payload["promoted_object"])
                    r_adset = request_with_retry("POST", f"{graph_base}/{ad_account_id}/adsets", data=adset_req, timeout=25).json()
                    if not r_adset.get("id"):
                        raise RuntimeError(f"Meta AdSet creation failed: {r_adset}")
                    meta_adset_id = str(r_adset["id"])
                registry_status = "PAUSED_CAMPAIGN_AND_ADSET_CREATED"
                api_execution["meta_adset_id"] = meta_adset_id
                api_execution["objects_created_on_meta"].append("AdSet (PAUSED)")
                api_execution["objects_staged_locally_in_blueprint"] = ["creative_payload"]
                _sync_registry(registry_status)

            # Full paused Creative + Ad flow for ALL formats: STATIC, VIDEO, CAROUSEL, CATALOG, and UNIFIED_3AD!
            if args.push_full_paused:
                specs_to_push = creative_payload["ads"] if args.ad_pack == "unified_3ad" else [creative_payload]
                for c_spec in specs_to_push:
                    created = create_paused_creative_and_ad(
                        ad_account_id,
                        meta_adset_id,
                        c_spec,
                        token,
                        graph_base,
                        video_thumb_path=args.video_thumb_path,
                    )
                    created_creative_ids.append(created["creative_id"])
                    created_ad_ids.append(created["ad_id"])
                    api_execution["objects_created_on_meta"].append(f"AdCreative:{created['format']} ({created['creative_id']})")
                    api_execution["objects_created_on_meta"].append(f"Ad:{created['format']} PAUSED ({created['ad_id']})")
                    _sync_registry("PAUSED_CREATING_ADS")

                registry_status = "PAUSED_FULL_STACK_CREATED"
                api_execution["meta_creative_ids"] = created_creative_ids
                api_execution["meta_ad_ids"] = created_ad_ids
                api_execution["objects_staged_locally_in_blueprint"] = []
                preview_bundle = fetch_ad_preview_and_links(
                    ad_account_id, meta_campaign_id, created_ad_ids, token, graph_base, run_id=run_id
                )
                api_execution["previews"] = preview_bundle
                _sync_registry(registry_status)
                print(f"[API] Created {len(created_ad_ids)} PAUSED Ad(s). Ads Manager: {preview_bundle['ads_manager_url']}")
                if preview_bundle["shareable_links"]:
                    print(f"[PREVIEW] Shareable Preview Link(s): {', '.join(preview_bundle['shareable_links'])}")
        except Exception as exc:
            error_note = str(exc)
            if isinstance(exc, AmbiguousDeliveryError) and not created_campaign_this_run and not created_product_set_this_run:
                _sync_registry("UNKNOWN_NEEDS_RECONCILIATION", error_note)
            else:
                rb_status, orphans = rollback_created_meta_objects(
                    graph_base,
                    token,
                    campaign_id=(meta_campaign_id if created_campaign_this_run else ""),
                    product_set_id=(created_product_set_id if created_product_set_this_run else ""),
                    no_rollback=args.no_rollback,
                )
                if orphans:
                    error_note = f"{error_note} | ORPHANS_REMAINING: {', '.join(orphans)}"
                _sync_registry(rb_status, error_note)
            raise
    else:
        meta_campaign_id = "PENDING_TOKEN"
        _sync_registry("PAUSED_BLUEPRINT")
        print("[INFO] META_ACCESS_TOKEN / META_AD_ACCOUNT_ID not configured in .env — saved PAUSED blueprint locally.")

    blueprint: Dict[str, Any] = {
        "run_id": run_id,
        "campaign_type": args.type,
        "campaign_type_label": spec["label"],
        "ad_format": ad_format.upper(),
        "ad_pack": args.ad_pack,
        "target_countries": countries_list,
        "resolved_landing_url": landing_url,
        "no_price_mention": bool(args.no_price_mention),
        "compliance_check": compliance_report,
        "placeholder_warnings": placeholder_warnings,
        "placement_preset": args.placements,
        "placement_note": PLACEMENT_PRESETS[args.placements]["note"],
        "pre_launch_pricing_gate": pricing_gate,
        "catalog_mode": catalog_mode,
        "product_set": staged_product_set or ({"id": product_set_id} if product_set_id else None),
        "safety_state": "PAUSED (Zero spend until manually enabled by human in Meta Ads Manager)",
        "api_execution": api_execution,
        "targeting_resolution_notes": targeting_resolution_notes,
        "campaign_payload": campaign_payload,
        "adset_payload": adset_payload,
        "creative_payload": creative_payload,
    }

    with open(bp_path, "w", encoding="utf-8") as f:
        json.dump(blueprint, f, indent=2, ensure_ascii=False)
    print(f"[OK] Saved Meta {args.type} ({ad_format.upper()}) Campaign API Blueprint -> {bp_path}")


if __name__ == "__main__":
    main()
