#!/usr/bin/env python3
"""
Unified read-only Meta Ads & Organic Analytics reporter.

Hardened Capabilities:
- Configurable Graph API version, exponential-backoff retries, and full cursor pagination via scripts/http_client.py.
- Unit-economics-driven decision engine (COGS, Shipping, RTO/Return %, Break-Even ROAS, RTO-Adjusted Net ROAS, CAC/CPA)
  loaded from brand/products.json + brand/brand_tokens.json + CLI overrides (zero hardcoded INR-era 1.5x / 25 / 1000 numbers).
- Statistical sample-size guards on Win (>= min_purchases_for_win) and Leak (>= min_clicks_for_leak) classifications.
- Separated Website (LC/PC) vs. WhatsApp (CTWA) placement tables and machine-readable outputs/analytics/latest_ads_health.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from http_client import meta_graph_url, meta_paginate, request_with_retry  # noqa: E402
import paths as studio_paths  # noqa: E402

DEFAULT_AD_ACCOUNT = "act_XXXXXXXXXXXX"
DEFAULT_CUTOFF_DATE = os.getenv("ANALYTICS_CUTOFF_DATE", "")
CURRENCY = ""  # Zero silent '$' default — resolved from brand_tokens.json, .env, or live Meta Ad Account currency
CAMPAIGNS_CSV = str(studio_paths.META_CAMPAIGNS_CSV)
LATEST_HEALTH_JSON = str(studio_paths.ADS_HEALTH_JSON)
HEALTH_HISTORY_JSONL = str(studio_paths.ADS_HISTORY_JSONL)

ACTION_KEYS = {
    "lpv": ["landing_page_view", "omni_landing_page_view"],
    "atc": ["add_to_cart", "omni_add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"],
    "ic": ["initiate_checkout", "omni_initiated_checkout", "offsite_conversion.fb_pixel_initiate_checkout"],
    "purchase": ["purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"],
    "wa_chat": [
        "onsite_conversion.messaging_conversation_started_7d",
        "onsite_conversion.total_messaging_connection",
    ],
}

DATE_PRESET_DAYS = {
    "last_7d": 7,
    "last_30d": 30,
    "maximum": 30,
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


def load_json_if_exists(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def estimate_test_budget(target_cpa: Optional[float], target_conversions: int = 15, days: int = 7) -> Dict[str, Any]:
    """Size a statistically meaningful test budget from unit-economics Target CPA (#9)."""
    if not target_cpa or target_cpa <= 0:
        return {"configured": False, "note": "Cannot size test budget — configure COGS / Target CPA in brand/products.json first."}
    total = round(target_cpa * target_conversions, 2)
    return {
        "configured": True,
        "target_cpa": round(target_cpa, 2),
        "target_conversions": target_conversions,
        "recommended_test_budget_total": total,
        "recommended_daily_budget": round(total / max(1, days), 2),
        "days": days,
    }


def compute_unit_economics_thresholds(
    products_data: Optional[Dict[str, Any]] = None,
    brand_tokens: Optional[Dict[str, Any]] = None,
    gross_margin_pct_override: Optional[float] = None,
    rto_pct_override: Optional[float] = None,
    target_cpa_override: Optional[float] = None,
    target_cost_per_chat_override: Optional[float] = None,
    leak_spend_override: Optional[float] = None,
    fatigue_threshold_override: Optional[float] = None,
    min_win_purchases_override: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Derive Break-Even ROAS, RTO-Adjusted Break-Even ROAS, Win ROAS, and Leak Spend thresholds
    STRICTLY from configured catalog COGS/shipping/margin (never fabricates fake 35 / 60% / 10% fallbacks).
    """
    pdata = products_data if products_data is not None else load_json_if_exists(str(studio_paths.PRODUCTS_JSON))
    btok = brand_tokens if brand_tokens is not None else load_json_if_exists(str(studio_paths.BRAND_TOKENS_JSON))
    store_ue = pdata.get("store_unit_economics") or btok.get("unit_economics") or {}

    margin_samples: List[float] = []
    price_samples: List[float] = []
    rto_samples: List[float] = []
    raw_default_ship = store_ue.get("default_shipping_cost")
    shipping_configured = raw_default_ship is not None
    default_ship = float(raw_default_ship) if raw_default_ship is not None else 0.0

    for p in pdata.get("products", []):
        if p.get("is_duplicate_listing"):
            continue
        p_ue = p.get("unit_economics") or {}
        p_ship_raw = p_ue.get("shipping_cost")
        if p_ship_raw is not None:
            shipping_configured = True
        ship = float(p_ship_raw) if p_ship_raw is not None else default_ship
        if p_ue.get("rto_pct") is not None:
            rto_samples.append(float(p_ue["rto_pct"]))
        for v in p.get("variants", []):
            price = float(v.get("price") or 0.0)
            if price <= 0:
                continue
            price_samples.append(price)
            cogs = v.get("cogs") if v.get("cogs") is not None else p_ue.get("cogs")
            if cogs is not None:
                net_contrib = price - float(cogs) - ship
                margin_samples.append((net_contrib / price) * 100.0)

    explicit_margin = store_ue.get("gross_margin_pct")
    fatigue_thresh = float(
        fatigue_threshold_override
        if fatigue_threshold_override is not None
        else (store_ue.get("fatigue_frequency_threshold") or 2.4)
    )
    min_purch = int(
        min_win_purchases_override
        if min_win_purchases_override is not None
        else (store_ue.get("min_purchases_for_win") or 3)
    )
    min_chats = int(store_ue.get("min_chats_for_win") or 10)
    min_clicks = int(store_ue.get("min_clicks_for_leak") or 30)

    rto_from_store = store_ue.get("target_rto_pct")
    raw_rto: Optional[float] = (
        float(rto_pct_override)
        if rto_pct_override is not None
        else ((sum(rto_samples) / len(rto_samples)) if rto_samples else (float(rto_from_store) if rto_from_store is not None else None))
    )

    # Zero made-up profitability fallbacks (#9): analytics still reports ALL spend/CTR/CPC/ROAS/funnel/fatigue metrics!
    if gross_margin_pct_override is None and not margin_samples and explicit_margin is None:
        return {
            "configured": False,
            "note": "Cannot judge profitability — unit economics (COGS / gross_margin_pct) are not configured in brand/products.json (all spend, funnel, CTR, Gross ROAS & fatigue metrics still shown).",
            "shipping_configured": shipping_configured,
            "rto_configured": raw_rto is not None,
            "avg_catalog_price": round(sum(price_samples) / len(price_samples), 2) if price_samples else (float(store_ue["avg_price"]) if store_ue.get("avg_price") else None),
            "gross_margin_pct": None,
            "rto_pct": round(min(max(raw_rto, 0.0), 80.0), 2) if raw_rto is not None else None,
            "break_even_roas": None,
            "rto_adjusted_break_even_roas": None,
            "win_roas_threshold": None,
            "target_cpa": float(target_cpa_override) if target_cpa_override is not None else (float(store_ue["target_cpa"]) if store_ue.get("target_cpa") is not None else None),
            "target_cost_per_chat": float(target_cost_per_chat_override) if target_cost_per_chat_override is not None else (float(store_ue["target_cost_per_chat"]) if store_ue.get("target_cost_per_chat") is not None else None),
            "leak_spend_threshold": float(leak_spend_override) if leak_spend_override is not None else (float(store_ue["leak_spend_threshold"]) if store_ue.get("leak_spend_threshold") is not None else None),
            "fatigue_frequency_threshold": fatigue_thresh,
            "min_purchases_for_win": min_purch,
            "min_chats_for_win": min_chats,
            "min_clicks_for_leak": min_clicks,
        }

    avg_price = (sum(price_samples) / len(price_samples)) if price_samples else (
        float(store_ue["avg_price"]) if store_ue.get("avg_price") else None
    )
    derived_margin_pct = (sum(margin_samples) / len(margin_samples)) if margin_samples else float(explicit_margin)
    gross_margin_pct = float(gross_margin_pct_override) if gross_margin_pct_override is not None else derived_margin_pct
    if gross_margin_pct <= 0.0:
        return {
            "configured": True,
            "note": f"WARNING: Non-positive unit margin ({gross_margin_pct:.2f}% — COGS + shipping >= selling price). Unprofitable at any ROAS!",
            "shipping_configured": shipping_configured,
            "rto_configured": raw_rto is not None,
            "avg_catalog_price": round(avg_price, 2) if avg_price else None,
            "gross_margin_pct": round(gross_margin_pct, 2),
            "rto_pct": round(min(max(raw_rto, 0.0), 80.0), 2) if raw_rto is not None else None,
            "break_even_roas": None,
            "rto_adjusted_break_even_roas": None,
            "win_roas_threshold": None,
            "target_cpa": None,
            "target_cost_per_chat": None,
            "leak_spend_threshold": None,
            "fatigue_frequency_threshold": fatigue_thresh,
            "min_purchases_for_win": min_purch,
            "min_chats_for_win": min_chats,
            "min_clicks_for_leak": min_clicks,
            "budget_sizing": None,
        }
    gross_margin_pct = min(gross_margin_pct, 99.0)
    margin_ratio = gross_margin_pct / 100.0

    rto_pct: Optional[float] = round(min(max(raw_rto, 0.0), 80.0), 2) if raw_rto is not None else None
    delivery_keep_ratio = max(0.10, 1.0 - (rto_pct / 100.0)) if rto_pct is not None else 1.0

    break_even_roas = round(1.0 / margin_ratio, 2)
    rto_adjusted_break_even_roas = round(1.0 / (margin_ratio * delivery_keep_ratio), 2) if rto_pct is not None else None
    win_roas_threshold = round((rto_adjusted_break_even_roas or break_even_roas) * 1.25, 2)

    default_cpa = float(store_ue["target_cpa"]) if store_ue.get("target_cpa") is not None else (
        round(avg_price * margin_ratio * delivery_keep_ratio * 0.8, 2) if avg_price else None
    )
    target_cpa = float(target_cpa_override) if target_cpa_override is not None else default_cpa

    default_chat_cost = float(store_ue["target_cost_per_chat"]) if store_ue.get("target_cost_per_chat") is not None else (
        round(target_cpa * 0.15, 2) if target_cpa else None
    )
    target_cost_per_chat = float(target_cost_per_chat_override) if target_cost_per_chat_override is not None else default_chat_cost

    leak_spend_threshold = (
        float(leak_spend_override)
        if leak_spend_override is not None
        else (
            float(store_ue["leak_spend_threshold"])
            if store_ue.get("leak_spend_threshold") is not None
            else (round(target_cpa * 2.0, 2) if target_cpa else None)
        )
    )

    notes_parts = []
    if not shipping_configured:
        notes_parts.append("shipping not configured (margin excludes shipping)")
    if rto_pct is None:
        notes_parts.append("RTO % not configured (set target_rto_pct or 0 for prepaid-only)")

    return {
        "configured": True,
        "note": "; ".join(notes_parts) if notes_parts else "",
        "shipping_configured": shipping_configured,
        "rto_configured": rto_pct is not None,
        "avg_catalog_price": round(avg_price, 2) if avg_price else None,
        "gross_margin_pct": round(gross_margin_pct, 2),
        "rto_pct": rto_pct,
        "break_even_roas": break_even_roas,
        "rto_adjusted_break_even_roas": rto_adjusted_break_even_roas,
        "win_roas_threshold": win_roas_threshold,
        "target_cpa": round(target_cpa, 2) if target_cpa else None,
        "target_cost_per_chat": round(target_cost_per_chat, 2) if target_cost_per_chat else None,
        "leak_spend_threshold": leak_spend_threshold,
        "fatigue_frequency_threshold": fatigue_thresh,
        "min_purchases_for_win": min_purch,
        "min_chats_for_win": min_chats,
        "min_clicks_for_leak": min_clicks,
        "budget_sizing": estimate_test_budget(target_cpa),
    }


def extract_action(actions_list: Optional[List[Dict[str, Any]]], keys: List[str]) -> float:
    if not actions_list:
        return 0.0
    for a in actions_list:
        if a.get("action_type") in keys:
            return float(a.get("value", 0) or 0)
    return 0.0


def load_registered_campaign_ids(csv_path: str = CAMPAIGNS_CSV) -> Tuple[Set[str], Set[str]]:
    """Return (registered_campaign_ids, registered_campaign_names) from outputs/meta_campaigns_registry.csv."""
    c_ids: Set[str] = set()
    c_names: Set[str] = set()
    if os.path.exists(csv_path):
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                st = (row.get("status") or "").strip()
                if st in ("FAILED_ROLLED_BACK", "FAILED"):
                    continue
                cid = (row.get("meta_campaign_id") or "").strip()
                cname = (row.get("campaign_name") or "").strip()
                if cid and cid not in ("STAGED_ONLY", "PENDING_TOKEN", "READY"):
                    c_ids.add(cid)
                if cname:
                    c_names.add(cname)
    return c_ids, c_names


def fetch_campaign_metadata(token: str, ad_account: str, graph_base: str) -> Dict[str, Dict[str, Any]]:
    """Fetch campaign created_time, name, and objective across all pages for cohort classification."""
    rows = meta_paginate(
        f"{graph_base}/{ad_account}/campaigns",
        params={"fields": "id,name,created_time,start_time,objective,effective_status", "limit": 200, "access_token": token},
    )
    return {c["id"]: c for c in rows if c.get("id")}


def fetch_adset_metadata(token: str, ad_account: str, graph_base: str) -> Dict[str, Dict[str, Any]]:
    """Fetch adset destination_type, optimization_goal, and effective_status (for learning-phase detection)."""
    rows = meta_paginate(
        f"{graph_base}/{ad_account}/adsets",
        params={"fields": "id,name,campaign_id,destination_type,optimization_goal,effective_status,learning_stage_info", "limit": 200, "access_token": token},
    )
    return {a["id"]: a for a in rows if a.get("id")}


def is_current_campaign(
    campaign_id: str,
    campaign_name: str,
    camp_meta: Dict[str, Dict[str, Any]],
    reg_ids: Set[str],
    reg_names: Set[str],
    cutoff_date: str = DEFAULT_CUTOFF_DATE,
    campaign_prefix: str = "",
) -> bool:
    """True if campaign was created on/after cutoff_date (if set), matches campaign_prefix (if set), or is in registry."""
    if not cutoff_date and not campaign_prefix:
        return True
    if campaign_id in reg_ids or campaign_name in reg_names:
        return True
    if campaign_prefix:
        pfx = f"{campaign_prefix.rstrip('_')}_"
        if (campaign_name or "").startswith(pfx):
            return True
    cm = camp_meta.get(campaign_id, {})
    created = (cm.get("created_time") or cm.get("start_time") or "")[:10]
    if cutoff_date and created and created >= cutoff_date:
        return True
    return False


def fetch_insights(
    token: str,
    target_id: str,
    graph_base: str,
    level: str = "campaign",
    date_preset: str = "last_7d",
    breakdowns: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    params: Dict[str, Any] = {
        "level": level,
        "date_preset": date_preset,
        "action_attribution_windows": json.dumps(["7d_click", "1d_view"]),
        "fields": (
            "date_start,date_stop,campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,objective,"
            "spend,impressions,reach,frequency,clicks,ctr,cpc,cpm,"
            "inline_link_clicks,inline_link_click_ctr,cost_per_inline_link_click,"
            "actions,action_values,purchase_roas,website_purchase_roas"
        ),
        "limit": limit,
        "access_token": token,
    }
    if breakdowns:
        params["breakdowns"] = breakdowns
    return meta_paginate(f"{graph_base}/{target_id}/insights", params=params)


def compute_actual_days_span(rows: List[Dict[str, Any]], date_preset: str) -> int:
    """Compute true day count from Meta `date_start`/`date_stop` (so `maximum` is never hardcoded to 30d)."""
    starts: List[datetime] = []
    stops: List[datetime] = []
    for r in rows or []:
        ds = str(r.get("date_start") or "")[:10]
        de = str(r.get("date_stop") or "")[:10]
        try:
            if ds:
                starts.append(datetime.strptime(ds, "%Y-%m-%d"))
            if de:
                stops.append(datetime.strptime(de, "%Y-%m-%d"))
        except ValueError:
            pass
    if starts and stops:
        return max(1, (max(stops) - min(starts)).days + 1)
    return DATE_PRESET_DAYS.get(date_preset, 7)


def compute_trailing_baselines(history_path: Optional[str] = None) -> Tuple[Optional[float], Optional[float]]:
    """Read prior snapshots from ads_health_history.jsonl to compute real trailing_7d_avg_daily_spend & trailing_cpa (#15)."""
    hp = history_path or HEALTH_HISTORY_JSONL
    if not hp or not os.path.exists(hp):
        return None, None
    daily_spends: List[float] = []
    cpas: List[float] = []
    try:
        with open(hp, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except json.JSONDecodeError:
                    continue
                ds = rec.get("estimated_daily_spend")
                if ds is not None and float(ds) > 0:
                    daily_spends.append(float(ds))
                cpa = rec.get("cac_cpa")
                if cpa is not None and float(cpa) > 0:
                    cpas.append(float(cpa))
    except Exception:
        return None, None
    recent_spends = daily_spends[-7:]
    recent_cpas = cpas[-7:]
    avg_spend = round(sum(recent_spends) / len(recent_spends), 2) if recent_spends else None
    avg_cpa = round(sum(recent_cpas) / len(recent_cpas), 2) if recent_cpas else None
    return avg_spend, avg_cpa


def append_health_history(snapshot: Dict[str, Any], history_path: str = HEALTH_HISTORY_JSONL) -> None:
    os.makedirs(os.path.dirname(history_path) or ".", exist_ok=True)
    with open(history_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(snapshot, ensure_ascii=False) + "\n")


def _num(d: Dict[str, Any], key: str) -> float:
    try:
        return float(d.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _pct(num: float, den: float) -> str:
    return f"{(num / den * 100):.2f}%" if den > 0 else "0.00%"


def is_whatsapp_adset(row: Dict[str, Any], adset_meta: Dict[str, Dict[str, Any]]) -> bool:
    """Classify an adset/insight row as WhatsApp (CTWA) vs Website (LC/PC)."""
    as_id = row.get("adset_id", "")
    am = adset_meta.get(as_id, {})
    dest = (am.get("destination_type") or "").upper()
    opt = (am.get("optimization_goal") or "").upper()
    if "WHATSAPP" in dest or opt in ("CONVERSATIONS", "REPLIES"):
        return True
    if dest in ("WEBSITE", "SHOP_AUTOMATIC") or opt in ("LANDING_PAGE_VIEWS", "OFFSITE_CONVERSIONS", "LINK_CLICKS"):
        return False
    wa_chats = extract_action(row.get("actions", []), ACTION_KEYS["wa_chat"])
    lpv = extract_action(row.get("actions", []), ACTION_KEYS["lpv"])
    obj = (row.get("objective") or "").upper()
    if obj == "OUTCOME_ENGAGEMENT" or (wa_chats > 0 and lpv == 0):
        return True
    return False


def aggregate_campaign_summary(camps: List[Dict[str, Any]], account_reach: Optional[float] = None) -> Dict[str, Any]:
    """Synthesize summary dict from filtered campaign rows; uses deduplicated account-level reach when available (#10)."""
    spend = sum(_num(c, "spend") for c in camps)
    impr = sum(_num(c, "impressions") for c in camps)
    # Never sum campaign reach when deduplicated account_reach is available (summing double-counts overlapping users!)
    reach = account_reach if (account_reach is not None and account_reach > 0) else max((_num(c, "reach") for c in camps), default=0.0)
    clicks = sum(_num(c, "inline_link_clicks") or _num(c, "clicks") for c in camps)
    lpv = sum(extract_action(c.get("actions", []), ACTION_KEYS["lpv"]) for c in camps)
    atc = sum(extract_action(c.get("actions", []), ACTION_KEYS["atc"]) for c in camps)
    ic = sum(extract_action(c.get("actions", []), ACTION_KEYS["ic"]) for c in camps)
    purch = sum(extract_action(c.get("actions", []), ACTION_KEYS["purchase"]) for c in camps)
    wa_chat = sum(extract_action(c.get("actions", []), ACTION_KEYS["wa_chat"]) for c in camps)
    rev = sum(extract_action(c.get("action_values", []), ACTION_KEYS["purchase"]) for c in camps)

    return {
        "spend": spend,
        "impressions": impr,
        "reach": reach,
        "frequency": (impr / reach) if reach > 0 else 0.0,
        "inline_link_clicks": clicks,
        "inline_link_click_ctr": (clicks / impr * 100.0) if impr > 0 else 0.0,
        "cpm": (spend / impr * 1000.0) if impr > 0 else 0.0,
        "actions": [
            {"action_type": "landing_page_view", "value": lpv},
            {"action_type": "add_to_cart", "value": atc},
            {"action_type": "initiate_checkout", "value": ic},
            {"action_type": "purchase", "value": purch},
            {"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": wa_chat},
        ],
        "action_values": [{"action_type": "purchase", "value": rev}],
    }


def build_separated_placement_tables(
    adset_pl_rows: List[Dict[str, Any]],
    adset_meta: Dict[str, Dict[str, Any]],
) -> List[str]:
    """Build Table 2A (Website Placements) and Table 2B (WhatsApp Placements) separated by destination."""
    web_agg: Dict[Tuple[str, str], Dict[str, float]] = {}
    wa_agg: Dict[Tuple[str, str], Dict[str, float]] = {}

    for r in adset_pl_rows:
        key = (r.get("publisher_platform", "?"), r.get("platform_position", "?"))
        target = wa_agg if is_whatsapp_adset(r, adset_meta) else web_agg
        b = target.setdefault(key, {"spend": 0.0, "impr": 0.0, "clicks": 0.0, "lpv": 0.0, "wa": 0.0, "purch": 0.0})
        b["spend"] += _num(r, "spend")
        b["impr"] += _num(r, "impressions")
        b["clicks"] += _num(r, "inline_link_clicks") or _num(r, "clicks")
        b["lpv"] += extract_action(r.get("actions", []), ACTION_KEYS["lpv"])
        b["wa"] += extract_action(r.get("actions", []), ACTION_KEYS["wa_chat"])
        b["purch"] += extract_action(r.get("actions", []), ACTION_KEYS["purchase"])

    lines: List[str] = []
    if web_agg:
        lines.append("### Table 2A: Website Campaigns (`LC` / `PC`) — Real Estate (Placement) Cut")
        lines.append(f"| Platform | Placement | Spend ({CURRENCY}) | Ad Views (Impr) | Web Link Clicks | LPV | CTR (%) | LPV / Click (%) | Cost / LPV ({CURRENCY}) | Purchases |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for (plat, pos), m in sorted(web_agg.items(), key=lambda x: -x[1]["spend"]):
            ctr = (m["clicks"] / m["impr"] * 100.0) if m["impr"] > 0 else 0.0
            lpv_rate = (m["lpv"] / m["clicks"] * 100.0) if m["clicks"] > 0 else 0.0
            cost_lpv = f"{(m['spend'] / m['lpv']):,.2f}" if m["lpv"] > 0 else "—"
            lines.append(
                f"| {plat} | {pos} | {m['spend']:,.2f} | {int(m['impr']):,} | {int(m['clicks']):,} | "
                f"{int(m['lpv']):,} | {ctr:.2f}% | {lpv_rate:.1f}% | {cost_lpv} | {int(m['purch'])} |"
            )
        lines.append("")

    if wa_agg:
        lines.append("### Table 2B: WhatsApp Campaigns (`CTWA`) — Real Estate (Placement) Cut")
        lines.append(f"| Platform | Placement | Spend ({CURRENCY}) | Ad Views (Impr) | WA Link Clicks | Chats Started | CTR (%) | Chats / Click (%) | Cost / Chat ({CURRENCY}) |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
        for (plat, pos), m in sorted(wa_agg.items(), key=lambda x: -x[1]["spend"]):
            ctr = (m["clicks"] / m["impr"] * 100.0) if m["impr"] > 0 else 0.0
            chat_rate = (m["wa"] / m["clicks"] * 100.0) if m["clicks"] > 0 else 0.0
            cost_chat = f"{(m['spend'] / m['wa']):,.2f}" if m["wa"] > 0 else "—"
            lines.append(
                f"| {plat} | {pos} | {m['spend']:,.2f} | {int(m['impr']):,} | {int(m['clicks']):,} | "
                f"{int(m['wa']):,} | {ctr:.2f}% | {chat_rate:.1f}% | {cost_chat} |"
            )
        lines.append("")

    return lines


def classify_ad_performance(
    spend: float,
    clicks: float,
    purchases: float,
    revenue: float,
    wa_chats: float,
    frequency: float,
    ue: Dict[str, Any],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Classify an ad using editable unit-economics & sample-size guards (returns CANNOT JUDGE PROFIT if unconfigured)."""
    roas = (revenue / spend) if spend > 0 else 0.0
    rto_pct = float(ue.get("rto_pct") or 0.0)
    net_roas = roas * (1.0 - rto_pct / 100.0)
    fatigue_thresh = float(ue.get("fatigue_frequency_threshold") or 2.4)
    min_purch = int(ue.get("min_purchases_for_win") or 3)
    min_chats = int(ue.get("min_chats_for_win") or 10)
    min_clicks = int(ue.get("min_clicks_for_leak") or 30)

    if not ue.get("configured", True) or ue.get("win_roas_threshold") is None:
        if frequency > fatigue_thresh:
            return f"FATIGUE (>{fatigue_thresh:.1f})", None, None
        return ("UNPROFITABLE MARGIN" if ue.get("configured") else "UNIT ECON UNCONFIGURED"), None, None

    win_roas = float(ue["win_roas_threshold"])
    leak_spend = ue.get("leak_spend_threshold")
    chat_target = ue.get("target_cost_per_chat")

    win_msg: Optional[str] = None
    leak_msg: Optional[str] = None

    if spend > 0 and purchases >= min_purch and roas >= win_roas:
        cpa = spend / purchases
        status = "SCALE WIN"
        win_msg = (
            f"{int(purchases)} purchases, {roas:.2f}x Gross ROAS ({net_roas:.2f}x Net after {rto_pct:.0f}% RTO; "
            f"CPA {CURRENCY}{cpa:,.2f}) on {CURRENCY}{spend:,.2f} spend"
        )
    elif spend > 0 and chat_target and wa_chats >= min_chats and (spend / wa_chats) <= chat_target:
        status = "CHAT WIN"
        win_msg = (
            f"{int(wa_chats)} messaging chats at {CURRENCY}{(spend / wa_chats):,.2f}/chat "
            f"(target <= {CURRENCY}{chat_target:,.2f}) on {CURRENCY}{spend:,.2f} spend"
        )
    elif leak_spend and spend >= leak_spend and purchases == 0 and wa_chats == 0 and clicks >= min_clicks:
        status = "BUDGET LEAK"
        leak_msg = (
            f"{CURRENCY}{spend:,.2f} spend (>= {CURRENCY}{leak_spend:,.2f}) across {int(clicks)} link clicks "
            f"with 0 purchases & 0 messaging chats (Freq {frequency:.2f})"
        )
    elif frequency > fatigue_thresh:
        status = f"FATIGUE (>{fatigue_thresh:.1f})"
    elif purchases > 0 and purchases < min_purch and roas >= win_roas:
        status = f"EARLY SIGNAL (<{min_purch} conv)"
    elif purchases > 0 or wa_chats > 0:
        status = "ACTIVE"
    else:
        status = "LEARNING / LOW SAMPLE"

    return status, win_msg, leak_msg


def build_ads_markdown(
    data: Dict[str, Any],
    scope: str,
    campaign_id: str,
    date_preset: str,
    depth: str,
    cohort: str = "current",
    cutoff_date: str = DEFAULT_CUTOFF_DATE,
    campaign_prefix: str = "BMS",
    ue: Optional[Dict[str, float]] = None,
) -> Tuple[str, Dict[str, Any]]:
    ue_cfg = ue or compute_unit_economics_thresholds()
    acc_list = data.get("account_summary", [])
    all_camps = data.get("campaign_insights", [])
    all_ads = data.get("ad_insights", [])
    camp_meta = data.get("campaign_metadata", {})
    adset_meta = data.get("adset_metadata", {})
    reg_ids, reg_names = load_registered_campaign_ids()

    def _keep(c_id: str, c_name: str) -> bool:
        curr = is_current_campaign(c_id, c_name, camp_meta, reg_ids, reg_names, cutoff_date, campaign_prefix)
        if cohort == "current":
            return curr
        if cohort == "legacy":
            return not curr
        return True

    camps = [c for c in all_camps if _keep(c.get("campaign_id", ""), c.get("campaign_name", ""))]
    ads = [a for a in all_ads if _keep(a.get("campaign_id", ""), a.get("campaign_name", ""))]
    excluded_count = len(all_camps) - len(camps)

    acct_reach = _num(acc_list[0], "reach") if acc_list else None
    if scope == "campaign" and campaign_id:
        camps = [c for c in camps if c.get("campaign_id") == campaign_id]
        ads = [a for a in ads if a.get("campaign_id") == campaign_id]
        summary = camps[0] if camps else {}
    elif cohort in ("current", "legacy"):
        summary = aggregate_campaign_summary(camps, account_reach=(acct_reach if excluded_count == 0 else None)) if camps else {}
    else:
        summary = acc_list[0] if acc_list else (aggregate_campaign_summary(camps, account_reach=acct_reach) if camps else {})

    spend = _num(summary, "spend")
    impr = _num(summary, "impressions")
    reach = _num(summary, "reach")
    freq = _num(summary, "frequency")
    clicks = _num(summary, "inline_link_clicks") or _num(summary, "clicks")
    ctr = _num(summary, "inline_link_click_ctr") or _num(summary, "ctr")
    cpm = _num(summary, "cpm")

    actions = summary.get("actions", [])
    vals = summary.get("action_values", [])
    lpv = extract_action(actions, ACTION_KEYS["lpv"])
    atc = extract_action(actions, ACTION_KEYS["atc"])
    ic = extract_action(actions, ACTION_KEYS["ic"])
    purch = extract_action(actions, ACTION_KEYS["purchase"])
    wa_chats = extract_action(actions, ACTION_KEYS["wa_chat"])
    rev = extract_action(vals, ACTION_KEYS["purchase"])
    roas = (rev / spend) if spend > 0 else 0.0
    rto_val = ue_cfg.get("rto_pct")
    net_rev = rev * (1.0 - float(rto_val) / 100.0) if rto_val is not None else rev
    net_roas = (net_rev / spend) if spend > 0 else 0.0
    cac_cpa = (spend / purch) if purch > 0 else 0.0

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: List[str] = [
        f"# Meta Ads Analytics Report ({scope.upper()} — Cohort: `{cohort.upper()}`)",
        f"- **Generated:** {now_str}",
        f"- **Ad Account:** `{data.get('ad_account_id', DEFAULT_AD_ACCOUNT)}`",
        f"- **Date Preset:** `{date_preset}` | **Depth:** `{depth}` | **Cohort Filter:** `{cohort}` (Cutoff: `{cutoff_date}`)",
        "",
    ]

    if cohort == "current":
        lines.append(
            f"> [!NOTE] **Post-Cutoff Filter Active (`--cohort current`):** Showing `{len(camps)}` campaign(s) launched on/after `{cutoff_date}` (or prefixed `{campaign_prefix}_`). "
            f"`{excluded_count}` historical legacy campaign(s) were ignored by default. Pass `--cohort all` or `--cohort legacy` for historical benchmarks."
        )
        lines.append("")

    ue_ok = bool(ue_cfg.get("configured", True))
    fatigue_thresh = float(ue_cfg.get("fatigue_frequency_threshold") or 2.4)
    learning_adsets = [
        a.get("name") or aid
        for aid, a in adset_meta.items()
        if "LEARNING" in str(a.get("effective_status") or "").upper()
        or str((a.get("learning_stage_info") or {}).get("status") or "").upper() in {"LEARNING", "FAIL"}
    ]
    active_campaign_ids = [
        cid for cid, cm in camp_meta.items() if str(cm.get("effective_status") or "").upper() == "ACTIVE"
    ]

    if ue_ok and ue_cfg.get("break_even_roas") is not None:
        rto_lbl = f"{ue_cfg['rto_pct']:.1f}%" if ue_cfg.get("rto_pct") is not None else "unset"
        rto_be_lbl = f"`{ue_cfg['rto_adjusted_break_even_roas']:.2f}x`" if ue_cfg.get("rto_adjusted_break_even_roas") is not None else "`n/a (RTO unset)`"
        note_extra = f" · _Note: {ue_cfg['note']}_" if ue_cfg.get("note") else ""
        ue_banner = (
            f"> [!IMPORTANT] **Active Unit-Economics Thresholds (`brand/products.json`):** Gross Margin `{ue_cfg['gross_margin_pct']:.1f}%` · "
            f"Expected RTO/Return `{rto_lbl}` · **Break-Even ROAS `{ue_cfg['break_even_roas']:.2f}x`** "
            f"(**RTO-Adjusted Break-Even {rto_be_lbl}**) · "
            f"Scale Win `>= {ue_cfg['win_roas_threshold']:.2f}x` (`>= {int(ue_cfg['min_purchases_for_win'])}` purchases, starter benchmark) · "
            f"Attribution Window: `7d_click / 1d_view`{note_extra}."
        )
    elif ue_ok and ue_cfg.get("gross_margin_pct") is not None:
        ue_banner = f"> [!CAUTION] **{ue_cfg.get('note') or 'Non-positive unit margin'}** · Attribution Window: `7d_click / 1d_view`."
    else:
        ue_banner = (
            "> [!WARNING] **Unit economics not configured yet:** Cannot judge break-even ROAS until COGS/margin is added in `brand/products.json` "
            "(all spend, CTR, CPC, funnel, Gross ROAS, placement & fatigue metrics are still reported below). Attribution Window: `7d_click / 1d_view`."
        )

    lines.extend(
        [
            "## 1. Executive Health, Unit Economics & Funnel Drop-Off",
            "",
            ue_banner,
            "",
            "| Metric | Value | Unit Economics / Funnel Rate |",
            "|---|---|---|",
            f"| Spend | {CURRENCY}{spend:,.2f} | Gross ROAS: {roas:.2f}x (Gross Rev: {CURRENCY}{rev:,.2f}) |",
            f"| RTO-Adjusted Net Revenue | {CURRENCY}{net_rev:,.2f} | **Net ROAS: {net_roas:.2f}x**" + (f" vs Break-Even `{ue_cfg['break_even_roas']:.2f}x` |" if ue_ok else " (Break-Even: unconfigured) |"),
            f"| Impressions / Reach | {int(impr):,} / {int(reach):,} | Frequency: {freq:.2f} (Threshold: `{fatigue_thresh:.1f}`) |",
            f"| Link Clicks | {int(clicks):,} | Link CTR: {ctr:.2f}% · CPM: {CURRENCY}{cpm:.2f} |",
            f"| WhatsApp / Messaging Chats | {int(wa_chats):,} | Cost/Chat: {CURRENCY}{(spend / wa_chats):.2f} |" if wa_chats > 0 else "| WhatsApp / Messaging Chats | 0 | — |",
            f"| Landing Page Views (LPV) | {int(lpv):,} | Click -> LPV: {_pct(lpv, clicks)} |",
            f"| Add to Cart (ATC) | {int(atc):,} | LPV -> ATC: {_pct(atc, lpv)} |",
            f"| Initiate Checkout (IC) | {int(ic):,} | ATC -> IC: {_pct(ic, atc)} |",
            f"| Purchases (Meta Attributed) | {int(purch):,} | IC -> Purchase: {_pct(purch, ic)} (**CAC/CPA: {CURRENCY}{cac_cpa:.2f}**) |" if purch > 0 else "| Purchases (Meta Attributed) | 0 | IC -> Purchase: 0.00% |",
            "",
        ]
    )

    if learning_adsets:
        lines.append(f"> [!NOTE] **Learning-Phase AdSets ({len(learning_adsets)}):** `{', '.join(learning_adsets[:6])}` — avoid premature edits until learning stabilizes.")
        lines.append("")

    if studio_paths.SHOPIFY_AUDIT_MD.exists() and purch > 0:
        lines.append("> [!NOTE] **Shopify Order Reconciliation:** Compare Meta-attributed purchases above against verified Shopify orders in `outputs/shopify_store_audit.md` (Meta's 7d-click/1d-view window can over-attribute vs. last-click Shopify UTM orders).")
        lines.append("")

    fatigued = [a for a in ads if _num(a, "frequency") > fatigue_thresh]
    if fatigued:
        lines.append(f"> [!WARNING] **Creative Fatigue Alert:** {len(fatigued)} ad(s) have Frequency > {fatigue_thresh:.1f}.")
        lines.append("")

    wins: List[str] = []
    leaks: List[str] = []
    ad_rows_md: List[str] = []
    for a in sorted(ads, key=lambda x: _num(x, "spend"), reverse=True)[:25]:
        as_ = _num(a, "spend")
        af = _num(a, "frequency")
        aclicks = _num(a, "inline_link_clicks") or _num(a, "clicks")
        actr = _num(a, "inline_link_click_ctr") or _num(a, "ctr")
        alpv = extract_action(a.get("actions", []), ACTION_KEYS["lpv"])
        ap = extract_action(a.get("actions", []), ACTION_KEYS["purchase"])
        awa = extract_action(a.get("actions", []), ACTION_KEYS["wa_chat"])
        ar = extract_action(a.get("action_values", []), ACTION_KEYS["purchase"])
        status_badge, win_msg, leak_msg = classify_ad_performance(as_, aclicks, ap, ar, awa, af, ue_cfg)
        ad_name = a.get("ad_name", "?")
        ad_rows_md.append(
            f"| {ad_name} | {as_:,.2f} | {af:.2f} | {actr:.2f}% | {int(alpv)} | {int(awa)} | {int(ap)} | {status_badge} |"
        )
        if win_msg:
            wins.append(f"- **{ad_name}**: {win_msg}")
        if leak_msg:
            leaks.append(f"- **{ad_name}**: {leak_msg}")

    days_window = compute_actual_days_span(acc_list or camps or ads, date_preset)
    trailing_spend, trailing_cpa = compute_trailing_baselines()
    health_snapshot = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ad_account_id": data.get("ad_account_id", DEFAULT_AD_ACCOUNT),
        "date_preset": date_preset,
        "actual_days_span": days_window,
        "attribution_window": "7d_click / 1d_view",
        "currency": CURRENCY or data.get("account_currency") or "unset",
        "cohort": cohort,
        "total_spend": round(spend, 2),
        "estimated_daily_spend": round(spend / max(1, days_window), 2),
        "trailing_7d_avg_daily_spend": trailing_spend,
        "trailing_cpa": trailing_cpa,
        "gross_roas": round(roas, 2),
        "net_roas": round(net_roas, 2) if ue_cfg.get("rto_pct") is not None else None,
        "break_even_roas": ue_cfg.get("break_even_roas"),
        "rto_adjusted_break_even_roas": ue_cfg.get("rto_adjusted_break_even_roas"),
        "target_cpa": ue_cfg.get("target_cpa"),
        "purchases": int(purch),
        "cac_cpa": round(cac_cpa, 2),
        "fatigued_ads_count": len(fatigued),
        "max_observed_frequency": round(max([_num(a, "frequency") for a in ads], default=freq), 2),
        "budget_leaks_count": len(leaks),
        "wins_count": len(wins),
        "active_campaign_ids": active_campaign_ids,
        "learning_adsets_count": len(learning_adsets),
    }

    cur_hdr = CURRENCY.strip() or str(data.get("account_currency") or "currency unset")
    if depth == "quick":
        lines.append("## 2. Campaigns by Spend")
        lines.append("")
        if not camps:
            lines.append("_No campaigns in this cohort have recorded spend yet._")
            return "\n".join(lines) + "\n", health_snapshot
        lines.append(f"| Campaign | Spend ({cur_hdr}) | Impr | Link Clicks | LPV | WA Chats | Purchases | Gross ROAS | Net ROAS |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for c in sorted(camps, key=lambda x: _num(x, "spend"), reverse=True)[:15]:
            cs = _num(c, "spend")
            clpv = extract_action(c.get("actions", []), ACTION_KEYS["lpv"])
            cp = extract_action(c.get("actions", []), ACTION_KEYS["purchase"])
            cwa = extract_action(c.get("actions", []), ACTION_KEYS["wa_chat"])
            cr = extract_action(c.get("action_values", []), ACTION_KEYS["purchase"])
            croas = (cr / cs) if cs > 0 else 0.0
            cnet_str = f"{(croas * (1.0 - ue_cfg['rto_pct'] / 100.0)):.2f}x" if ue_cfg.get("rto_pct") is not None else "n/a (RTO unset)"
            lines.append(
                f"| {c.get('campaign_name','?')} | {cs:,.2f} | {int(_num(c,'impressions')):,} | "
                f"{int(_num(c,'inline_link_clicks')):,} | {int(clpv)} | {int(cwa)} | {int(cp)} | {croas:.2f}x | {cnet_str} |"
            )
        return "\n".join(lines) + "\n", health_snapshot

    # Full dissection
    lines.append("## 2. Audience & Real Estate (Placement) Efficiency Matrix")
    lines.append("")

    adset_pl_raw = data.get("adset_placement_breakdown", [])
    adset_pl = [r for r in adset_pl_raw if _keep(r.get("campaign_id", ""), r.get("campaign_name", ""))]
    if adset_pl:
        lines.extend(build_separated_placement_tables(adset_pl, adset_meta))
    else:
        pl = sorted(data.get("placement_breakdown", []), key=lambda x: _num(x, "spend"), reverse=True)[:10]
        if pl and (cohort == "all" or camps):
            lines.append("### Placements (Top 10 by Spend)")
            lines.append(f"| Platform | Position | Spend ({CURRENCY}) | CTR (%) | LPV | WA Chats | Purchases |")
            lines.append("|---|---|---:|---:|---:|---:|---:|")
            for row in pl:
                rlpv = extract_action(row.get("actions", []), ACTION_KEYS["lpv"])
                rp = extract_action(row.get("actions", []), ACTION_KEYS["purchase"])
                rwa = extract_action(row.get("actions", []), ACTION_KEYS["wa_chat"])
                lines.append(
                    f"| {row.get('publisher_platform','?')} | {row.get('platform_position','?')} | "
                    f"{_num(row,'spend'):,.2f} | {_num(row,'inline_link_click_ctr'):.2f}% | {int(rlpv)} | {int(rwa)} | {int(rp)} |"
                )
            lines.append("")

    ag = sorted(data.get("age_gender_breakdown", []), key=lambda x: _num(x, "spend"), reverse=True)[:12]
    if ag and (cohort == "all" or camps):
        lines.append("### Age × Gender (Top 12 by Spend)")
        lines.append(f"| Age | Gender | Spend ({CURRENCY}) | Link Clicks | WA Chats | Purchases | CPA ({CURRENCY}) |")
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        for row in ag:
            rs = _num(row, "spend")
            rp = extract_action(row.get("actions", []), ACTION_KEYS["purchase"])
            rwa = extract_action(row.get("actions", []), ACTION_KEYS["wa_chat"])
            cpa = f"{(rs / rp):,.2f}" if rp > 0 else "—"
            lines.append(f"| {row.get('age','?')} | {row.get('gender','?')} | {rs:,.2f} | {int(_num(row,'inline_link_clicks')):,} | {int(rwa)} | {int(rp)} | {cpa} |")
        lines.append("")

    reg = sorted(data.get("region_breakdown", []), key=lambda x: _num(x, "spend"), reverse=True)[:10]
    if reg and (cohort == "all" or camps):
        lines.append("### Regions (Top 10 by Spend)")
        lines.append(f"| Region | Spend ({CURRENCY}) | Link Clicks | Purchases |")
        lines.append("|---|---:|---:|---:|")
        for row in reg:
            rp = extract_action(row.get("actions", []), ACTION_KEYS["purchase"])
            lines.append(f"| {row.get('region','?')} | {_num(row,'spend'):,.2f} | {int(_num(row,'inline_link_clicks')):,} | {int(rp)} |")
        lines.append("")

    lines.append("## 3. Creative Performance & Fatigue Tracker")
    lines.append("")
    lines.append(f"| Ad Name | Spend ({CURRENCY}) | Freq | Link CTR | LPV | WA Chats | Purchases | Status |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
    lines.extend(ad_rows_md)

    lines.extend(["", "## 4. Statistically Guarded Wins vs. Budget Leaks", "", "### Scale Wins"])
    lines.extend(
        wins
        or [
            f"- No ads met the Scale Win rule (`>= {int(ue_cfg['min_purchases_for_win'])}` purchases & Gross ROAS `>= {ue_cfg['win_roas_threshold']:.2f}x`, or `>= {int(ue_cfg['min_chats_for_win'])}` chats at `<= {CURRENCY}{ue_cfg['target_cost_per_chat']:.2f}/chat`)."
        ]
    )
    lines.extend(["", "### Budget Leaks"])
    lines.extend(
        leaks
        or [
            f"- No single ad spent `>= {CURRENCY}{ue_cfg['leak_spend_threshold']:,.2f}` across `>= {int(ue_cfg['min_clicks_for_leak'])}` link clicks with `0` conversions."
        ]
    )
    return "\n".join(lines) + "\n", health_snapshot


def fetch_organic_markdown(token: str, graph_base: str) -> str:
    p_res = request_with_retry(
        "GET",
        f"{graph_base}/me/accounts",
        params={
            "fields": "id,name,access_token,fan_count,followers_count,instagram_business_account{id,username,followers_count,media_count}",
            "access_token": token,
        },
        timeout=30,
    ).json()
    if "error" in p_res:
        raise RuntimeError(f"Meta API error: {p_res['error'].get('message', 'unknown')}")

    lines = ["# Meta Organic Social Audit", f"- **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", ""]
    for p in p_res.get("data", []):
        ptok = p.get("access_token", token)
        ig = p.get("instagram_business_account") or {}
        lines.append(f"## FB Page: {p.get('name')} (Followers: {p.get('followers_count', 0)})")
        lines.append(f"- **IG:** @{ig.get('username', '?')} · Followers: {ig.get('followers_count', 0)} · Media: {ig.get('media_count', 0)}")
        posts = request_with_retry(
            "GET",
            f"{graph_base}/{p['id']}/posts",
            params={"fields": "id,message,created_time,permalink_url", "limit": 15, "access_token": ptok},
            timeout=30,
        ).json()
        lines.append("")
        for po in posts.get("data", [])[:15]:
            msg = (po.get("message") or "").replace("\n", " ")[:120]
            lines.append(f"- [{po.get('created_time', '')[:10]}] {msg}")
        lines.append("")
    return "\n".join(lines)


def resolve_analytics_currency(
    brand_tokens: Dict[str, Any],
    env: Dict[str, str],
    meta_account_currency: str = "",
) -> str:
    """Resolve display currency prefix with ZERO silent '$' default.

    Priority:
      1) brand/brand_tokens.json -> market.currency_symbol / currency_symbol
      2) .env / environment BRAND_CURRENCY_SYMBOL
      3) brand/brand_tokens.json -> market.currency_code / currency_code (e.g. 'INR ')
      4) Live Meta Ad Account billing currency (e.g. 'INR ', 'USD ')
      5) '' (unitless — never silently assumes '$')
    """
    market = (brand_tokens or {}).get("market") or {}
    sym = (
        str(market.get("currency_symbol") or (brand_tokens or {}).get("currency_symbol") or "").strip()
        or str((env or {}).get("BRAND_CURRENCY_SYMBOL") or os.getenv("BRAND_CURRENCY_SYMBOL") or "").strip()
    )
    if sym:
        return sym
    code = (
        str(market.get("currency_code") or (brand_tokens or {}).get("currency_code") or "").strip().upper()
        or str((env or {}).get("BRAND_CURRENCY_CODE") or os.getenv("BRAND_CURRENCY_CODE") or "").strip().upper()
        or str(meta_account_currency or "").strip().upper()
    )
    return f"{code} " if code else ""


def fetch_ad_account_currency(token: str, ad_account_id: str, graph_base: str) -> str:
    """Read Meta Ad Account billing currency (ISO-4217) via Graph API."""
    if not token or not ad_account_id or "XXXX" in ad_account_id:
        return ""
    try:
        res = request_with_retry(
            "GET",
            f"{graph_base}/{ad_account_id}",
            params={"fields": "currency", "access_token": token},
            timeout=20,
        ).json()
        return str(res.get("currency") or "").strip().upper()
    except Exception:
        return ""


def main() -> None:
    global CURRENCY
    env = load_env()
    brand_tokens = load_json_if_exists(str(studio_paths.BRAND_TOKENS_JSON))
    CURRENCY = resolve_analytics_currency(brand_tokens, env)
    default_acc = env.get("META_AD_ACCOUNT_ID") or os.getenv("META_AD_ACCOUNT_ID") or DEFAULT_AD_ACCOUNT
    campaign_prefix = env.get("CAMPAIGN_PREFIX") or os.getenv("CAMPAIGN_PREFIX") or str(brand_tokens.get("campaign_prefix") or "")
    graph_base = meta_graph_url(env)

    parser = argparse.ArgumentParser(description="Unified Meta Ads & Organic Analytics reporter with unit economics & pagination.")
    parser.add_argument("--scope", default="account", choices=["account", "campaign", "organic"])
    parser.add_argument("--cohort", default="current", choices=["current", "legacy", "all"])
    parser.add_argument("--cutoff-date", default=DEFAULT_CUTOFF_DATE)
    parser.add_argument("--campaign-id", default="")
    parser.add_argument("--date-preset", default="last_7d", choices=["last_7d", "last_30d", "maximum"])
    parser.add_argument("--depth", default="quick", choices=["quick", "full"])
    parser.add_argument("--ad-account", default=default_acc)
    parser.add_argument("--offline-json", default="", help="Use a saved analytics JSON file instead of live API")
    parser.add_argument("--out", default="", help="Output markdown report path")

    # Unit-economics CLI overrides (#9, #10)
    parser.add_argument("--gross-margin-pct", type=float, default=None, help="Override gross margin % after COGS & shipping")
    parser.add_argument("--rto-pct", type=float, default=None, help="Override expected RTO / return / refund %")
    parser.add_argument("--target-cpa", type=float, default=None, help="Override target first-order CPA/CAC")
    parser.add_argument("--target-cost-per-chat", type=float, default=None, help="Override target cost per WhatsApp/messaging chat")
    parser.add_argument("--leak-spend-threshold", type=float, default=None, help="Override spend threshold for 0-conversion budget leak alerts")
    args = parser.parse_args()

    ue_cfg = compute_unit_economics_thresholds(
        gross_margin_pct_override=args.gross_margin_pct,
        rto_pct_override=args.rto_pct,
        target_cpa_override=args.target_cpa,
        target_cost_per_chat_override=args.target_cost_per_chat,
        leak_spend_override=args.leak_spend_threshold,
    )

    health_snapshot: Optional[Dict[str, Any]] = None
    if args.offline_json:
        with open(args.offline_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        md, health_snapshot = build_ads_markdown(
            data, args.scope, args.campaign_id, args.date_preset, args.depth, args.cohort, args.cutoff_date, campaign_prefix, ue_cfg
        )
    else:
        token = env.get("META_ACCESS_TOKEN", "")
        if not token:
            raise RuntimeError("META_ACCESS_TOKEN not set in .env. See docs/META_SETUP_GUIDE.md.")
        if args.scope == "organic":
            md = fetch_organic_markdown(token, graph_base)
        else:
            acct_cur = fetch_ad_account_currency(token, args.ad_account, graph_base)
            if not CURRENCY and acct_cur:
                CURRENCY = resolve_analytics_currency(brand_tokens, env, meta_account_currency=acct_cur)
            target = args.campaign_id if (args.scope == "campaign" and args.campaign_id) else args.ad_account
            data = {
                "ad_account_id": args.ad_account,
                "account_currency": acct_cur,
                "campaign_metadata": fetch_campaign_metadata(token, args.ad_account, graph_base),
                "adset_metadata": fetch_adset_metadata(token, args.ad_account, graph_base),
                "account_summary": fetch_insights(token, args.ad_account, graph_base, "account", args.date_preset),
                "campaign_insights": fetch_insights(token, args.ad_account, graph_base, "campaign", args.date_preset),
                "ad_insights": fetch_insights(token, target, graph_base, "ad", args.date_preset),
            }
            if args.depth == "full":
                data["age_gender_breakdown"] = fetch_insights(token, target, graph_base, "account", args.date_preset, "age,gender", 200)
                data["region_breakdown"] = fetch_insights(token, target, graph_base, "account", args.date_preset, "region", 200)
                data["placement_breakdown"] = fetch_insights(token, target, graph_base, "account", args.date_preset, "publisher_platform,platform_position", 200)
                data["adset_placement_breakdown"] = fetch_insights(token, target, graph_base, "adset", args.date_preset, "publisher_platform,platform_position", 500)
            md, health_snapshot = build_ads_markdown(
                data, args.scope, args.campaign_id, args.date_preset, args.depth, args.cohort, args.cutoff_date, campaign_prefix, ue_cfg
            )

    now_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_path = args.out or str(studio_paths.ANALYTICS_DIR / f"{now_date}_{args.scope}_{args.cohort}_{args.depth}.md")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)

    if health_snapshot and args.scope == "account":
        os.makedirs(os.path.dirname(LATEST_HEALTH_JSON), exist_ok=True)
        with open(LATEST_HEALTH_JSON, "w", encoding="utf-8") as f:
            json.dump(health_snapshot, f, indent=2)
        append_health_history(health_snapshot)

    print(f"Saved analytics report -> {out_path}")


if __name__ == "__main__":
    main()
