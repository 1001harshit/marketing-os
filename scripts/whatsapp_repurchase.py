#!/usr/bin/env python3
"""WhatsApp Cloud API repurchase reminder planner, queue previewer, mock tester, and sender.

Hardened Round-2 Guarantees:
- #1: Single canonical calling code (`brand_tokens.json -> market.calling_code` / `DEFAULT_COUNTRY_CODE`),
      never guesses US `+1`, rejects ambiguous 11-digit numbers starting with `1` unless calling_code=='1',
      and skips+reports malformed rows into `outputs/whatsapp_skipped_rows.csv` instead of crashing the batch.
- #2: Chat-native single-item approval (`--reminder-id <ONE_ID> --content-hash <HASH>`), `--all-pending` removed.
- #3: Requires `opt_in_source` & `opt_in_timestamp`, combines multiple due SKUs into ONE message per customer,
      verifies Meta template `status == APPROVED` before live send, renders preview from the exact API payload,
      writes `SENDING` before every POST (never resends `SENDING`/`SENT`/`UNKNOWN`), stops on rate limits (429/130429).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from compliance_check import assert_copy_compliant, assert_not_placeholder  # noqa: E402
from http_client import AmbiguousDeliveryError, meta_graph_url, request_with_retry  # noqa: E402
from approval_record import APPROVAL_FIELDS, record_approval, require_recorded_approval  # noqa: E402
from human_gate import compute_content_hash, require_single_item_approval  # noqa: E402
import paths as studio_paths  # noqa: E402

RULES_PATH = str(studio_paths.WA_RULES_JSON)
TOKENS_PATH = str(studio_paths.BRAND_TOKENS_JSON)
SUPPRESSION_CSV = str(studio_paths.WA_SUPPRESSION_CSV)
QUEUE_CSV = str(studio_paths.WA_QUEUE_CSV)
LIVE_LOG_CSV = str(studio_paths.WA_SENT_LOG_CSV)
MOCK_LOG_CSV = str(studio_paths.WA_MOCK_LOG_CSV)
SKIPPED_CSV = str(studio_paths.WA_SKIPPED_CSV)
PREVIEW_HTML = str(studio_paths.WA_PREVIEW_HTML)
PLAN_REPORT_MD = str(studio_paths.WA_PLAN_REPORT_MD)

RATE_LIMIT_META_CODES = {130429, 80007, 80008, 4, 17, 613}
SUPPRESSION_HEADERS = ["phone_e164", "opted_out_at", "reason"]
SKIPPED_HEADERS = ["timestamp_utc", "order_id", "raw_phone", "sku_id", "skip_reason"]

QUEUE_HEADERS = [
    "reminder_id", "created_at", "as_of_date", "order_id", "customer_name",
    "phone_e164", "sku_id", "product_name", "purchase_date", "qty",
    "repurchase_days", "days_since_purchase", "template_name", "language_code",
    "offer_hook", "product_url", "opt_in_source", "opt_in_timestamp",
    "content_hash", "preview_text", "approval_status", "send_mode",
    "meta_message_id", "notes",
    *APPROVAL_FIELDS,
]

LOG_HEADERS = [
    "timestamp_utc", "mode", "reminder_id", "order_id", "phone_e164",
    "sku_id", "status", "meta_message_id", "error",
]


def now_utc_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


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


def load_brand_tokens(path: str = TOKENS_PATH) -> Dict[str, Any]:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def resolve_default_country_code(rules_cfg: Dict[str, Any], env: Optional[Dict[str, str]] = None) -> str:
    """Resolve explicit calling code from ONE canonical market schema -> rules -> .env. Never guesses '1'."""
    tokens = load_brand_tokens()
    market = tokens.get("market") or {}
    e = env if env is not None else load_env()
    raw = (
        str(market.get("calling_code") or "").strip()
        or str(tokens.get("default_country_code") or "").strip()
        or str((rules_cfg.get("defaults") or {}).get("country_code") or "").strip()
        or str(e.get("DEFAULT_COUNTRY_CODE") or os.environ.get("DEFAULT_COUNTRY_CODE") or "").strip()
    )
    return re.sub(r"\D", "", raw)


def ensure_csv(path: str, headers: List[str]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(headers)


def read_csv_rows(path: str, headers: List[str]) -> List[Dict[str, str]]:
    ensure_csv(path, headers)
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv_rows(path: str, headers: List[str], rows: List[Dict[str, str]]) -> None:
    ensure_csv(path, headers)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in headers})
        f.flush()
        os.fsync(f.fileno())


def upsert_log_row(log_path: str, entry: Dict[str, str]) -> None:
    """Crash-safe log write: updates existing reminder_id row or appends, flushing immediately to disk."""
    rows = read_csv_rows(log_path, LOG_HEADERS)
    updated = False
    for r in rows:
        if r.get("reminder_id") == entry.get("reminder_id") and r.get("mode") == entry.get("mode"):
            r.update(entry)
            updated = True
            break
    if not updated:
        rows.append(entry)
    write_csv_rows(log_path, LOG_HEADERS, rows)


def load_suppressed_phones(path: str = SUPPRESSION_CSV) -> Set[str]:
    rows = read_csv_rows(path, SUPPRESSION_HEADERS)
    return {re.sub(r"\D", "", r.get("phone_e164", "") or "") for r in rows if re.sub(r"\D", "", r.get("phone_e164", "") or "")}


def action_record_opt_out(phone: str, reason: str = "STOP") -> None:
    digits = re.sub(r"\D", "", phone or "")
    if not (10 <= len(digits) <= 15):
        raise ValueError(f"Invalid E.164 phone for opt-out suppression: '{phone}' (include country code, e.g. +447700900123)")
    rows = read_csv_rows(SUPPRESSION_CSV, SUPPRESSION_HEADERS)
    if any(re.sub(r"\D", "", r.get("phone_e164", "")) == digits for r in rows):
        print(f"[OK] +{digits} is already on the STOP suppression list ({SUPPRESSION_CSV}).")
        return
    rows.append({"phone_e164": digits, "opted_out_at": now_utc_str(), "reason": reason or "STOP"})
    write_csv_rows(SUPPRESSION_CSV, SUPPRESSION_HEADERS, rows)
    print(f"[OK] Recorded STOP opt-out for +{digits} in {SUPPRESSION_CSV}.")


def load_rules(path: str = RULES_PATH) -> Dict[str, Any]:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Missing rules config: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def resolve_rule(rules_cfg: Dict[str, Any], sku_id: str) -> Dict[str, Any]:
    merged = dict(rules_cfg.get("defaults", {}))
    merged.update(rules_cfg.get("rules", {}).get(sku_id, {}))
    merged.setdefault("product_name", sku_id.replace("-", " ").title())
    merged.setdefault("product_url", "")
    merged.setdefault("enabled", False)
    return merged


def normalize_phone(raw_phone: str, default_cc: str = "") -> Optional[str]:
    """Normalize phone numbers to E.164 digits (without leading '+').

    - Never guesses US '+1': local numbers without '+'/'00' require an explicit `default_cc`.
    - Rejects ambiguous 11-digit numbers starting with '1' when no '+' prefix is given and `default_cc != '1'`.
    """
    raw = (raw_phone or "").strip()
    if not raw:
        return None
    has_intl_prefix = raw.startswith("+") or re.sub(r"[^\d+]", "", raw).startswith("00")
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("00"):
        digits = digits[2:]
        has_intl_prefix = True

    cc = re.sub(r"\D", "", default_cc or "")
    if not has_intl_prefix:
        if len(digits) == 11 and digits.startswith("0"):
            if not cc:
                raise ValueError(
                    f"Local phone '{raw_phone}' has no country code (+/00) and calling_code is unset. "
                    "Set market.calling_code in brand/brand_tokens.json or DEFAULT_COUNTRY_CODE in .env."
                )
            digits = cc + digits[1:]
        elif len(digits) == 10:
            if not cc:
                raise ValueError(
                    f"10-digit local phone '{raw_phone}' has no country code (+/00) and calling_code is unset. "
                    "Set market.calling_code in brand/brand_tokens.json or DEFAULT_COUNTRY_CODE in .env (never assuming +1)."
                )
            digits = cc + digits
        elif len(digits) == 11 and digits.startswith("1"):
            if cc != "1":
                raise ValueError(
                    f"Ambiguous 11-digit phone '{raw_phone}' starting with '1' without '+' prefix (calling_code='{cc or 'unset'}'). "
                    "Prefix with '+' (e.g. +1...) or verify the subscriber's country code."
                )
        elif cc and not digits.startswith(cc):
            raise ValueError(f"Ambiguous phone '{raw_phone}' without '+' prefix does not match calling_code '{cc}'.")
        elif not cc:
            raise ValueError(f"Phone '{raw_phone}' lacks '+' prefix and no calling_code is configured.")

    if not (11 <= len(digits) <= 15):
        raise ValueError(f"Normalized phone '{digits}' has invalid E.164 length ({len(digits)} digits).")
    if digits.startswith("91") and len(digits) != 12:
        raise ValueError(f"Indian (+91) phone '{digits}' must be 12 digits.")
    if digits.startswith("1") and len(digits) != 11:
        raise ValueError(f"NANP (+1) phone '{digits}' must be 11 digits.")
    return digits


def is_opted_in(val: str) -> bool:
    return (val or "").strip().lower() in {"1", "true", "yes", "opted_in"}


def parse_date(val: str) -> Optional[date]:
    s = (val or "").strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def build_meta_template_payload(row: Dict[str, str]) -> Dict[str, Any]:
    """Build the EXACT Meta WhatsApp Cloud API JSON payload (used for both preview and live POST)."""
    raw_name = (row.get("customer_name") or "").strip()
    first_name = raw_name.split()[0] if raw_name else ""
    return {
        "messaging_product": "whatsapp",
        "to": row["phone_e164"],
        "type": "template",
        "template": {
            "name": (row.get("template_name") or "").strip() or "repurchase_reminder_v1",
            "language": {"code": (row.get("language_code") or "").strip() or "en"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": first_name},
                        {"type": "text", "text": row.get("product_name", "")},
                        {"type": "text", "text": str(row.get("repurchase_days", ""))},
                        {"type": "text", "text": row.get("offer_hook", "")},
                        {"type": "text", "text": row.get("product_url", "")},
                    ],
                }
            ],
        },
    }


def render_payload_preview(payload: Dict[str, Any]) -> str:
    """Render human-readable preview directly from the exact Meta template components payload."""
    tmpl = payload.get("template") or {}
    params = (((tmpl.get("components") or [{}])[0]).get("parameters") or [])
    vals = [str(p.get("text", "")) for p in params]
    name = vals[0].strip() if len(vals) > 0 else ""
    prod = vals[1] if len(vals) > 1 else ""
    days = vals[2] if len(vals) > 2 else ""
    hook = vals[3] if len(vals) > 3 else ""
    url = vals[4] if len(vals) > 4 else ""
    greet = f"Hi {name}," if name else "Hi,"
    body_mid = f"it has been about {days} days since your {prod} order." if (days and prod) else ""
    reorder_line = f"\nLink: {url}" if url else ""
    return (
        f"[Template: {tmpl.get('name')} ({(tmpl.get('language') or {}).get('code')})]\n"
        f"{greet} {body_mid} {hook}".strip() + f"{reorder_line}\nReply STOP to opt out."
    )


def check_template_approved(
    token: str,
    waba_id: str,
    template_name: str,
    graph_base: str,
    language_code: str = "",
) -> None:
    """Verify the Meta WhatsApp template exists and has status == APPROVED before sending live (never skipped)."""
    if not str(waba_id or "").strip():
        raise RuntimeError(
            "WHATSAPP_BUSINESS_ACCOUNT_ID is required in .env to verify Meta WhatsApp template approval status "
            "before live send (template approval check cannot be skipped)."
        )
    resp = request_with_retry(
        "GET",
        f"{graph_base}/{waba_id}/message_templates",
        params={"name": template_name, "fields": "name,status,language", "access_token": token},
        timeout=20,
    )
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"Template status check failed for '{template_name}': {data['error']}")
    matches = [t for t in data.get("data", []) if t.get("name") == template_name]
    if not matches:
        raise RuntimeError(f"WhatsApp template '{template_name}' not found on WABA {waba_id}.")
    approved = [t for t in matches if str(t.get("status", "")).upper() == "APPROVED"]
    if not approved:
        statuses = [t.get("status") for t in matches]
        raise RuntimeError(f"WhatsApp template '{template_name}' is not APPROVED (status={statuses}).")
    if language_code:
        req_lang = language_code.strip().lower()
        lang_ok = [
            t for t in approved
            if not str(t.get("language") or "").strip() or str(t.get("language") or "").strip().lower() == req_lang
        ]
        if not lang_ok:
            avail_langs = [t.get("language") for t in approved]
            raise RuntimeError(
                f"WhatsApp template '{template_name}' is APPROVED only for language(s) {avail_langs}, not '{language_code}'."
            )


def plan_due_reminders(
    orders_csv: str,
    as_of_str: str = "",
    *,
    rules_path: str = RULES_PATH,
    suppression_csv: str = SUPPRESSION_CSV,
    live_log_csv: str = LIVE_LOG_CSV,
    skipped_csv: str = SKIPPED_CSV,
    default_cc_override: Optional[str] = None,
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Plan due reminders: skips+reports bad phones & missing consent, combines multiple SKUs per customer into 1 message."""
    if not os.path.exists(orders_csv):
        raise FileNotFoundError(f"Orders CSV not found: {orders_csv}")

    rules_cfg = load_rules(rules_path)
    default_cc = default_cc_override if default_cc_override is not None else resolve_default_country_code(rules_cfg)
    suppressed = load_suppressed_phones(suppression_csv)
    as_of = parse_date(as_of_str) or datetime.now(timezone.utc).date()

    # Load prior sent/sending/unknown log to prevent duplicate sends (splitting combined comma-joined order_ids!)
    # AND enforce phone-level min_days_between_reminders cooldown (#2)
    sent_rows = read_csv_rows(live_log_csv, LOG_HEADERS)
    already_sent_keys: Set[Tuple[str, str]] = set()
    last_contact_by_phone: Dict[str, date] = {}
    for r in sent_rows:
        if r.get("status", "").upper() not in {"SENT", "SENDING", "UNKNOWN"}:
            continue
        p_e164 = (r.get("phone_e164") or "").strip()
        if not p_e164:
            continue
        for oid in (r.get("order_id") or "").split(","):
            oid_clean = oid.strip()
            if oid_clean:
                already_sent_keys.add((p_e164, oid_clean))
        ts_raw = (r.get("timestamp_utc") or "").strip()
        sent_d = parse_date(ts_raw[:10]) if ts_raw else None
        if sent_d and (p_e164 not in last_contact_by_phone or sent_d > last_contact_by_phone[p_e164]):
            last_contact_by_phone[p_e164] = sent_d

    skipped: List[Dict[str, str]] = []
    grouped_by_phone: Dict[str, List[Dict[str, Any]]] = {}

    with open(orders_csv, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            order_id = (row.get("order_id") or "").strip()
            raw_phone = (row.get("phone") or row.get("phone_e164") or "").strip()
            sku_id = (row.get("sku_id") or row.get("handle") or "").strip()

            # 1. Opt-in + provenance gate (#3)
            if not is_opted_in(row.get("whatsapp_opt_in") or row.get("opt_in") or ""):
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "not_opted_in"})
                continue
            opt_src = (row.get("opt_in_source") or "").strip()
            opt_ts = (row.get("opt_in_timestamp") or "").strip()
            if not opt_src or not opt_ts:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "missing_opt_in_source_or_timestamp"})
                continue

            # 2. Phone normalization (skip & report bad rows instead of crashing whole run) (#1)
            try:
                phone_e164 = normalize_phone(raw_phone, default_cc)
                if not phone_e164:
                    raise ValueError("Empty phone number")
            except ValueError as exc:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": f"invalid_phone: {exc}"})
                continue

            # 3. STOP suppression check (#3)
            if phone_e164 in suppressed:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "opted_out_suppression"})
                continue

            # 4. Rule & timing check
            rule = resolve_rule(rules_cfg, sku_id)
            if not rule.get("enabled"):
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "sku_rule_disabled"})
                continue

            pdate = parse_date(row.get("purchase_date") or "")
            if not pdate:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "invalid_purchase_date"})
                continue

            qty = max(1, int(float(row.get("qty") or 1)))
            base_days = int(rule.get("repurchase_days", 45))
            rep_days = base_days * qty if rule.get("scale_by_qty", True) else base_days
            win_days = int(rule.get("window_days", 14))
            days_since = (as_of - pdate).days
            if not (rep_days <= days_since <= rep_days + win_days):
                continue

            if (phone_e164, order_id) in already_sent_keys:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": "already_sent_or_in_flight"})
                continue

            min_cd_days = int(rule.get("min_days_between_reminders", 14) or 0)
            last_d = last_contact_by_phone.get(phone_e164)
            if min_cd_days > 0 and last_d is not None and 0 <= (as_of - last_d).days < min_cd_days:
                skipped.append({"timestamp_utc": now_utc_str(), "order_id": order_id, "raw_phone": raw_phone, "sku_id": sku_id, "skip_reason": f"phone_cooldown_active ({min_cd_days}d)"})
                continue

            grouped_by_phone.setdefault(phone_e164, []).append(
                {
                    "order_id": order_id,
                    "customer_name": (row.get("customer_name") or "").strip(),
                    "phone_e164": phone_e164,
                    "sku_id": sku_id,
                    "product_name": rule["product_name"],
                    "purchase_date": pdate.isoformat(),
                    "qty": qty,
                    "repurchase_days": rep_days,
                    "days_since_purchase": days_since,
                    "template_name": rule.get("template_name", ""),
                    "language_code": rule.get("language_code", ""),
                    "offer_hook": rule.get("offer_hook", ""),
                    "product_url": rule.get("product_url", ""),
                    "opt_in_source": opt_src,
                    "opt_in_timestamp": opt_ts,
                }
            )

    # Combine multiple due SKUs for the SAME customer into ONE combined message (#3)
    planned: List[Dict[str, str]] = []
    ts_now = now_utc_str()
    for idx, (phone_e164, items) in enumerate(sorted(grouped_by_phone.items()), 1):
        primary = items[0]
        combined_products = " & ".join(dict.fromkeys(it["product_name"] for it in items))
        combined_skus = ",".join(dict.fromkeys(it["sku_id"] for it in items))
        combined_orders = ",".join(dict.fromkeys(it["order_id"] for it in items if it["order_id"]))
        rem_id = f"WA-{as_of.strftime('%Y%m%d')}-{idx:04d}"

        entry: Dict[str, str] = {
            "reminder_id": rem_id,
            "created_at": ts_now,
            "as_of_date": as_of.isoformat(),
            "order_id": combined_orders,
            "customer_name": primary["customer_name"],
            "phone_e164": phone_e164,
            "sku_id": combined_skus,
            "product_name": combined_products,
            "purchase_date": primary["purchase_date"],
            "qty": str(sum(int(it["qty"]) for it in items)),
            "repurchase_days": str(primary["repurchase_days"]),
            "days_since_purchase": str(primary["days_since_purchase"]),
            "template_name": primary["template_name"],
            "language_code": primary["language_code"],
            "offer_hook": primary["offer_hook"],
            "product_url": primary["product_url"],
            "opt_in_source": primary["opt_in_source"],
            "opt_in_timestamp": primary["opt_in_timestamp"],
            "approval_status": "PENDING_APPROVAL",
            "send_mode": "STAGED",
            "meta_message_id": "",
            "notes": f"Combined {len(items)} due SKU(s) into 1 customer message" if len(items) > 1 else "Single due SKU",
        }
        payload = build_meta_template_payload(entry)
        entry["content_hash"] = compute_content_hash(payload)
        entry["preview_text"] = render_payload_preview(payload)
        assert_copy_compliant([entry["offer_hook"], entry["preview_text"]], context=f"WhatsApp plan ({rem_id})")
        planned.append(entry)

    if skipped:
        write_csv_rows(skipped_csv, SKIPPED_HEADERS, skipped)

    return planned, skipped


def build_html_preview(queue_csv: str = QUEUE_CSV, preview_html: str = PREVIEW_HTML) -> None:
    rows = read_csv_rows(queue_csv, QUEUE_HEADERS)
    cards = []
    for r in rows:
        cards.append(
            f"<div class='card'><b>{html.escape(r.get('reminder_id',''))}</b> "
            f"[{html.escape(r.get('approval_status',''))}] hash=<code>{html.escape(r.get('content_hash',''))}</code><br/>"
            f"To: +{html.escape(r.get('phone_e164',''))} · Consent: {html.escape(r.get('opt_in_source',''))} ({html.escape(r.get('opt_in_timestamp',''))})<br/>"
            f"<pre>{html.escape(r.get('preview_text',''))}</pre></div>"
        )
    doc = (
        "<!doctype html><html><head><meta charset='utf-8'><title>WhatsApp Queue Preview</title>"
        "<style>body{font-family:sans-serif;background:#14171A;color:#fff;padding:24px}"
        ".card{background:#1E242B;border:1px solid #D9A441;border-radius:10px;padding:14px;margin-bottom:14px}"
        "pre{white-space:pre-wrap;background:#0e1114;padding:10px;border-radius:6px}</style></head>"
        f"<body><h1>WhatsApp Repurchase Preview Queue</h1>{''.join(cards) or '<p>No queued reminders.</p>'}</body></html>"
    )
    os.makedirs(os.path.dirname(preview_html) or ".", exist_ok=True)
    with open(preview_html, "w", encoding="utf-8") as f:
        f.write(doc)


def send_single_reminder(
    reminder_id: str,
    *,
    content_hash: str,
    mock_mode: bool = False,
    queue_csv: str = QUEUE_CSV,
    live_log_csv: str = LIVE_LOG_CSV,
    mock_log_csv: str = MOCK_LOG_CSV,
    suppression_csv: str = SUPPRESSION_CSV,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Send ONE exact WhatsApp reminder with hash-locked approval, SENDING-before-POST crash safety, and rate-limit stop."""
    rows = read_csv_rows(queue_csv, QUEUE_HEADERS)
    target = next((r for r in rows if r.get("reminder_id") == reminder_id), None)
    if not target:
        raise KeyError(f"Reminder '{reminder_id}' not found in {queue_csv}")

    payload = build_meta_template_payload(target)
    expected_hash = compute_content_hash(payload)

    # Re-verify STOP suppression before sending
    suppressed = load_suppressed_phones(suppression_csv)
    if target.get("phone_e164", "") in suppressed:
        target["approval_status"] = "SUPPRESSED_STOP"
        write_csv_rows(queue_csv, QUEUE_HEADERS, rows)
        raise PermissionError(f"Blocked: +{target.get('phone_e164')} is on the STOP suppression list.")

    # Verify consent provenance (#3)
    if not (target.get("opt_in_source") and target.get("opt_in_timestamp")):
        raise PermissionError(f"Blocked: '{reminder_id}' is missing opt_in_source or opt_in_timestamp.")

    # Verify compliance & non-placeholder URL (#6, #7)
    assert_copy_compliant([target.get("offer_hook", ""), target.get("preview_text", "")], context=f"WhatsApp send ({reminder_id})")
    if not mock_mode:
        assert_not_placeholder(urls=[target.get("product_url", "")], texts=[target.get("product_name", "")], context=f"WhatsApp live ({reminder_id})")

    # Crash-safe deduplication check: NEVER resend SENDING / SENT / UNKNOWN (#3, New #B)
    log_path = mock_log_csv if mock_mode else live_log_csv
    prior_logs = read_csv_rows(log_path, LOG_HEADERS)
    for pl in prior_logs:
        if pl.get("reminder_id") == reminder_id and pl.get("status", "").upper() in {"SENT", "SENDING", "UNKNOWN"}:
            return {
                "reminder_id": reminder_id,
                "status": f"SKIPPED_ALREADY_{pl.get('status', '').upper()}",
                "meta_message_id": pl.get("meta_message_id", ""),
            }

    if mock_mode:
        mock_id = f"wamid.MOCK_{int(time.time())}"
        upsert_log_row(
            mock_log_csv,
            {
                "timestamp_utc": now_utc_str(),
                "mode": "mock",
                "reminder_id": reminder_id,
                "order_id": target.get("order_id", ""),
                "phone_e164": target.get("phone_e164", ""),
                "sku_id": target.get("sku_id", ""),
                "status": "MOCK_SENT",
                "meta_message_id": mock_id,
                "error": "",
            },
        )
        return {"reminder_id": reminder_id, "status": "MOCK_SENT", "meta_message_id": mock_id}

    # Live send requires single-item, hash-locked, time-bounded human approval (#2)
    approved_at = require_recorded_approval(target, reminder_id, expected_hash=expected_hash)
    require_single_item_approval(
        reminder_id,
        "Live WhatsApp send",
        expected_hash=expected_hash,
        provided_hash=content_hash,
        approved_at=approved_at,
    )

    e = env if env is not None else load_env()
    token = e.get("WHATSAPP_CLOUD_TOKEN", "")
    phone_id = e.get("WHATSAPP_PHONE_NUMBER_ID", "")
    waba_id = e.get("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
    if not token or not phone_id or not waba_id:
        raise RuntimeError(
            "WHATSAPP_CLOUD_TOKEN, WHATSAPP_PHONE_NUMBER_ID, and WHATSAPP_BUSINESS_ACCOUNT_ID must all be set in .env "
            "(WABA ID is required so Meta template approval status is never skipped)."
        )

    graph_base = meta_graph_url(e)
    tmpl_lang = str((payload.get("template", {}).get("language") or {}).get("code") or "")
    check_template_approved(token, waba_id, payload["template"]["name"], graph_base, language_code=tmpl_lang)

    # Mark SENDING and flush to disk BEFORE making the HTTP POST (#3)
    log_entry = {
        "timestamp_utc": now_utc_str(),
        "mode": "live",
        "reminder_id": reminder_id,
        "order_id": target.get("order_id", ""),
        "phone_e164": target.get("phone_e164", ""),
        "sku_id": target.get("sku_id", ""),
        "status": "SENDING",
        "meta_message_id": "",
        "error": "",
    }
    upsert_log_row(live_log_csv, log_entry)

    try:
        resp = request_with_retry(
            "POST",
            f"{graph_base}/{phone_id}/messages",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=payload,
            timeout=25,
            allow_post_retry=False,
        )
    except AmbiguousDeliveryError as exc:
        log_entry["status"] = "UNKNOWN"
        log_entry["error"] = str(exc)
        upsert_log_row(live_log_csv, log_entry)
        target["send_mode"] = "UNKNOWN_VERIFY_IN_META"
        write_csv_rows(queue_csv, QUEUE_HEADERS, rows)
        raise

    body = resp.json() if resp.content else {}
    err_obj = body.get("error") or {}
    err_code = err_obj.get("code")
    if resp.status_code == 429 or err_code in RATE_LIMIT_META_CODES:
        log_entry["status"] = "FAILED"
        log_entry["error"] = f"RATE_LIMITED (HTTP {resp.status_code}, code={err_code}): {err_obj.get('message', '')}"
        upsert_log_row(live_log_csv, log_entry)
        raise RuntimeError(f"WhatsApp rate limit hit — stopping immediately: {log_entry['error']}")

    if resp.status_code >= 400 or "error" in body:
        log_entry["status"] = "FAILED"
        log_entry["error"] = f"HTTP {resp.status_code}: {err_obj.get('message', str(body)[:200])}"
        upsert_log_row(live_log_csv, log_entry)
        target["send_mode"] = "FAILED"
        write_csv_rows(queue_csv, QUEUE_HEADERS, rows)
        raise RuntimeError(f"WhatsApp send failed for {reminder_id}: {log_entry['error']}")

    msg_id = ((body.get("messages") or [{}])[0]).get("id", "")
    log_entry["status"] = "SENT"
    log_entry["meta_message_id"] = msg_id
    upsert_log_row(live_log_csv, log_entry)
    target["approval_status"] = "SENT"
    target["send_mode"] = "LIVE_SENT"
    target["meta_message_id"] = msg_id
    write_csv_rows(queue_csv, QUEUE_HEADERS, rows)
    return {"reminder_id": reminder_id, "status": "SENT", "meta_message_id": msg_id}


def main() -> int:
    parser = argparse.ArgumentParser(description="Hardened WhatsApp Repurchase Reminder CLI.")
    parser.add_argument(
        "--action",
        required=True,
        choices=["plan", "preview", "record-opt-out", "approve", "send-approved"],
    )
    parser.add_argument("--orders-csv", default="", help="Opted-in orders CSV with opt_in_source & opt_in_timestamp")
    parser.add_argument("--as-of", default="", help="Reference date YYYY-MM-DD (default: today UTC)")
    parser.add_argument("--reminder-id", default="", help="Single exact reminder ID (batch --all-pending removed)")
    parser.add_argument("--content-hash", default="", help="12-char SHA-256 hash shown in preview/chat")
    parser.add_argument("--phone", default="", help="E.164 phone for --action record-opt-out")
    parser.add_argument("--reason", default="STOP", help="Opt-out reason")
    parser.add_argument("--mock", action="store_true", help="Run offline mock send without hitting Meta Cloud API")
    parser.add_argument("--confirm-live", action="store_true", help="Required flag for live send-approved")
    args = parser.parse_args()

    if args.action == "record-opt-out":
        action_record_opt_out(args.phone, args.reason)
        return 0

    if args.action == "plan":
        if not args.orders_csv:
            raise ValueError("--orders-csv is required for --action plan.")
        planned, skipped = plan_due_reminders(args.orders_csv, args.as_of)
        write_csv_rows(QUEUE_CSV, QUEUE_HEADERS, planned)
        build_html_preview()
        print(json.dumps({"planned": len(planned), "skipped": len(skipped), "queue_csv": QUEUE_CSV, "skipped_csv": SKIPPED_CSV if skipped else None}, indent=2))
        return 0

    if args.action == "preview":
        build_html_preview()
        rows = read_csv_rows(QUEUE_CSV, QUEUE_HEADERS)
        for r in rows:
            print(f"- {r['reminder_id']} | hash={r['content_hash']} | +{r['phone_e164']} | {r['product_name']}")
        return 0

    if args.action == "approve":
        rows = read_csv_rows(QUEUE_CSV, QUEUE_HEADERS)
        target = next((r for r in rows if r.get("reminder_id") == args.reminder_id), None)
        if not target:
            raise KeyError(f"Reminder '{args.reminder_id}' not found.")
        if target.get("approval_status") not in {"PENDING_APPROVAL", "APPROVED"}:
            raise ValueError(f"Reminder '{args.reminder_id}' cannot be approved in status '{target.get('approval_status')}'.")
        payload = build_meta_template_payload(target)
        print(f"To: +{target.get('phone_e164')}\n{render_payload_preview(payload)}")
        record_approval(target, args.reminder_id, "WhatsApp send", expected_hash=compute_content_hash(payload), provided_hash=args.content_hash)
        write_csv_rows(QUEUE_CSV, QUEUE_HEADERS, rows)
        print(json.dumps({"ok": True, "reminder_id": args.reminder_id, "approval_status": "APPROVED"}, indent=2))
        return 0

    if args.action == "send-approved":
        if not args.reminder_id or "," in args.reminder_id:
            raise ValueError("Pass exactly ONE --reminder-id <ID> (bulk --all-pending is disabled for safety).")
        if not args.mock and not args.confirm_live:
            raise PermissionError("Refusing live send: pass --confirm-live --content-hash <HASH> or use --mock.")
        res = send_single_reminder(args.reminder_id, content_hash=args.content_hash, mock_mode=args.mock)
        print(json.dumps(res, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
