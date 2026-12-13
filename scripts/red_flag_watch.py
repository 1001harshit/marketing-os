#!/usr/bin/env python3
"""Read-only On-Demand Red-Flag Sentinel (`scripts/red_flag_watch.py`).

Checks:
1. Shopify catalog/pricing health & missing SKU visual assets.
2. Social & WhatsApp queue failures across canonical `outputs/*.csv` paths (with subdirectory fallback).
3. Paid Media spend-cap breaches, below-break-even Net ROAS, budget leaks, and creative fatigue (`frequency > 2.4`)
   from `outputs/analytics/latest_ads_health.json` and `outputs/meta_campaigns_registry.csv`.
4. Stale Studio Ops approvals and boolean `.env` key availability (NEVER reads, prints, or logs raw secret values).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ops  # noqa: E402
import paths as studio_paths  # noqa: E402

RULES_PATH = studio_paths.RED_FLAG_RULES_JSON


def _path_under(root: Path, canonical: Path) -> Path:
    """Resolve a canonical studio_paths Path cleanly under custom test `root` or default ROOT."""
    if root == studio_paths.ROOT:
        return canonical
    try:
        rel = canonical.relative_to(studio_paths.ROOT)
        return root / rel
    except ValueError:
        return canonical


def check_env_presence(rules: Dict[str, Any], root: Path = ROOT) -> Dict[str, bool]:
    """Boolean-only .env key availability check (zero secret exposure)."""
    env_path = root / ".env"
    present: Dict[str, bool] = {}
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                val = v.strip().strip('"').strip("'")
                present[k.strip()] = bool(val) and not val.lower().startswith("your_")
    studio_rules = rules.get("thresholds", {}).get("studio_ops", {})
    status: Dict[str, bool] = {}
    for k in studio_rules.get("optional_env_keys", []):
        status[k] = bool(present.get(k) or os.environ.get(k))
    shopify_keys = studio_rules.get("shopify_env_any_of", [])
    if shopify_keys:
        status["SHOPIFY_AUTH"] = any(bool(present.get(k) or os.environ.get(k)) for k in shopify_keys)
    return status


def _first_existing_paths(candidates: List[Path]) -> List[Path]:
    return [p for p in candidates if p.exists()]


def collect_flags(rules: Dict[str, Any], root: Path = ROOT) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []
    th = rules.get("thresholds", {})

    # 1. Shopify pricing bugs & missing SKU assets
    products_path = _path_under(root, studio_paths.PRODUCTS_JSON)
    if products_path.exists():
        prods = json.loads(products_path.read_text(encoding="utf-8"))
        bugs = int(prods.get("pricing_bugs_count", 0) or 0)
        if bugs > int(th.get("shopify", {}).get("max_pricing_bugs", 0)):
            findings.append(
                {
                    "category": "shopify",
                    "severity": "critical",
                    "title": f"Shopify pricing_bugs_count is {bugs}",
                    "detail": "brand/products.json reports inverted compare-at or pricing bugs.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Run shopify-store audit and fix pricing in Shopify Admin before spending on ads.",
                }
            )

    sku_assets_path = root / "brand" / "sku_assets.json"
    if sku_assets_path.exists() and th.get("shopify", {}).get("require_hero_sku_assets", True):
        sku_assets = json.loads(sku_assets_path.read_text(encoding="utf-8"))
        missing = sku_assets.get("missing_assets", [])
        if missing:
            findings.append(
                {
                    "category": "shopify",
                    "severity": "medium",
                    "title": "Missing HD packaging/cutouts for catalog SKUs",
                    "detail": f"{len(missing)} SKUs missing assets: {', '.join(missing[:6])}",
                    "owning_pod": "creative-pod",
                    "owner_hat": "Graphic Designer",
                    "proposed_fix": "Drop studio photos or cutouts into brand/inputs/graphic_designer/new_cutouts_or_photos/ and run brand-setup.",
                }
            )

    # 2. Social & WhatsApp failure checks (canonical outputs/*.csv + legacy subdir fallback) (#12)
    social_candidates = _first_existing_paths(
        [
            root / "outputs" / "social_schedule_queue.csv",
            root / "outputs" / "social" / "social_schedule_queue.csv",
        ]
    )
    if social_candidates and th.get("channels", {}).get("flag_failed_scheduled_posts", True):
        seen_post_ids = set()
        for social_csv in social_candidates:
            for row in ops.read_csv(social_csv):
                pid = row.get("post_id", "post")
                if pid in seen_post_ids:
                    continue
                status_blob = (
                    str(row.get("approval_status", ""))
                    + " "
                    + str(row.get("publish_result", ""))
                    + " "
                    + str(row.get("preview_notes", ""))
                ).lower()
                if "fail" in status_blob or "error" in status_blob:
                    seen_post_ids.add(pid)
                    findings.append(
                        {
                            "category": "social",
                            "severity": "high",
                            "title": f"Social queue failure on {pid}",
                            "detail": row.get("publish_result") or row.get("preview_notes") or "Scheduled post error",
                            "owning_pod": "execution-pod",
                            "owner_hat": "CEO",
                            "proposed_fix": f"Inspect {social_csv.relative_to(root).as_posix()} and re-stage media.",
                        }
                    )

    wa_candidates = _first_existing_paths(
        [
            root / "outputs" / "whatsapp_sent_log.csv",
            root / "outputs" / "whatsapp" / "whatsapp_sent_log.csv",
        ]
    )
    if wa_candidates and th.get("channels", {}).get("flag_whatsapp_send_failures", True):
        fails: List[Dict[str, str]] = []
        used_wa_path = wa_candidates[0]
        for wa_log in wa_candidates:
            rows = [r for r in ops.read_csv(wa_log) if r.get("status", "").lower() in {"failed", "error"}]
            if rows:
                fails.extend(rows)
                used_wa_path = wa_log
        if fails:
            findings.append(
                {
                    "category": "messaging",
                    "severity": "high",
                    "title": f"{len(fails)} WhatsApp live send error(s)",
                    "detail": fails[0].get("error") or fails[0].get("response_summary") or "Check WhatsApp Cloud API log",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": f"Inspect {used_wa_path.relative_to(root).as_posix()} and Meta template status.",
                }
            )

    # 3. Paid Media Spend Cap, Break-Even ROAS, Leaks & Creative Fatigue (#12)
    pm_cfg = th.get("paid_media", {})
    max_reg_budget = float(pm_cfg.get("max_registered_daily_budget", 0) or 0)
    reg_csv = root / "outputs" / "meta_campaigns_registry.csv"
    if reg_csv.exists():
        reg_rows = ops.read_csv(reg_csv)
        orphan_rows = [
            r for r in reg_rows
            if (r.get("status") or "").strip() in {"FAILED_ORPHANED_NEEDS_CLEANUP", "UNKNOWN_NEEDS_RECONCILIATION"}
        ]
        if orphan_rows:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "high",
                    "title": f"{len(orphan_rows)} Meta campaign/product-set run(s) need orphan cleanup or reconciliation",
                    "detail": orphan_rows[0].get("error") or f"run_id={orphan_rows[0].get('run_id', '?')} status={orphan_rows[0].get('status', '?')}",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Inspect outputs/meta_campaigns_registry.csv and delete/reconcile listed meta_campaign_id / meta_product_set_id in Meta Ads Manager.",
                }
            )
        if max_reg_budget > 0:
            cap_cur = str(pm_cfg.get("currency_code") or "").strip().upper()
            budgets_by_currency: Dict[str, float] = {}
            for row in reg_rows:
                cid = (row.get("meta_campaign_id") or "").strip()
                st = (row.get("status") or "").strip()
                if cid and cid not in {"STAGED_ONLY", "PENDING_TOKEN", "READY"} and st not in {"FAILED_ROLLED_BACK", "FAILED"}:
                    raw_b = row.get("daily_budget") or row.get("daily_budget_inr") or "0"
                    r_cur = str(row.get("currency") or cap_cur or "UNSPECIFIED").strip().upper()
                    try:
                        budgets_by_currency[r_cur] = budgets_by_currency.get(r_cur, 0.0) + float(raw_b)
                    except ValueError:
                        pass
            if len([k for k in budgets_by_currency if k != "UNSPECIFIED"]) > 1:
                findings.append(
                    {
                        "category": "paid_media",
                        "severity": "high",
                        "title": "Mixed currencies detected in outputs/meta_campaigns_registry.csv",
                        "detail": f"Registered daily budgets span multiple currencies: {budgets_by_currency}. Never sum different currencies together.",
                        "owning_pod": "execution-pod",
                        "owner_hat": "CEO",
                        "proposed_fix": "Verify ad account currency alignment before comparing total daily spend against your cap.",
                    }
                )
            for cur_k, created_budget_sum in budgets_by_currency.items():
                if cap_cur and cur_k != "UNSPECIFIED" and cur_k != cap_cur:
                    continue
                if created_budget_sum > max_reg_budget:
                    cur_lbl = f" {cur_k}" if cur_k != "UNSPECIFIED" else ""
                    findings.append(
                        {
                            "category": "paid_media",
                            "severity": "high",
                            "title": f"Registered Meta daily budget ({created_budget_sum:.0f}{cur_lbl}) exceeds cap ({max_reg_budget:.0f}{cur_lbl})",
                            "detail": f"Created campaigns in outputs/meta_campaigns_registry.csv total {created_budget_sum:.2f}{cur_lbl}/day.",
                            "owning_pod": "execution-pod",
                            "owner_hat": "CEO",
                            "proposed_fix": "Audit active/paused campaign budgets in Meta Ads Manager or update max_registered_daily_budget in ops/red_flag_rules.json.",
                        }
                    )

    ads_health_path = root / "outputs" / "analytics" / "latest_ads_health.json"
    if ads_health_path.exists():
        try:
            ah = json.loads(ads_health_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            ah = {}

        est_daily = float(ah.get("estimated_daily_spend", 0) or 0)
        max_daily_spend = float(pm_cfg.get("max_daily_spend", 0) or 0)
        if max_daily_spend > 0 and est_daily > max_daily_spend:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "critical",
                    "title": f"Estimated daily Meta spend ({est_daily:.2f}) exceeds max_daily_spend ({max_daily_spend:.2f})",
                    "detail": f"Total spend {ah.get('total_spend')} over {ah.get('date_preset')} window.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Review Meta Ads daily spend caps immediately.",
                }
            )

        total_spend = float(ah.get("total_spend", 0) or 0)
        net_roas = float(ah.get("net_roas", 0) or 0)
        be_roas = float(ah.get("break_even_roas", 0) or 0)
        if pm_cfg.get("flag_below_break_even_roas", True) and total_spend > 0 and be_roas > 0 and net_roas < be_roas:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "high",
                    "title": f"Paid Ads Net ROAS ({net_roas:.2f}x) is below Break-Even ({be_roas:.2f}x)",
                    "detail": f"Account spent {total_spend:.2f} ({ah.get('date_preset')}) at {net_roas:.2f}x RTO-adjusted Net ROAS.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "Strategist",
                    "proposed_fix": "Pause bleeding ad sets and review outputs/analytics/ report.",
                }
            )

        leaks_cnt = int(ah.get("budget_leaks_count", 0) or 0)
        if pm_cfg.get("flag_budget_leaks", True) and leaks_cnt > 0:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "high",
                    "title": f"{leaks_cnt} paid ad budget leak(s) detected with 0 conversions",
                    "detail": "One or more ads exceeded 2x target CPA across >=30 clicks without converting.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Inspect Section 4 (Budget Leaks) of the latest Meta Ads Analytics report.",
                }
            )

        max_freq = float(pm_cfg.get("max_ad_frequency", 2.4) or 2.4)
        obs_freq = float(ah.get("max_observed_frequency", 0) or 0)
        fatigued_cnt = int(ah.get("fatigued_ads_count", 0) or 0)
        if fatigued_cnt > 0 or obs_freq > max_freq:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "medium",
                    "title": f"Creative fatigue detected ({fatigued_cnt} ad(s) > {max_freq:.1f} frequency)",
                    "detail": f"Max observed ad frequency is {obs_freq:.2f}.",
                    "owning_pod": "creative-pod",
                    "owner_hat": "Strategist",
                    "proposed_fix": "Rotate fresh creative hooks via creative-pod.",
                }
            )

        # 3-extra: Spend-cap-not-set critical alert, 3x spend spike, CPA +50% spike, and PAUSED -> ACTIVE without approval (#12, #13, #16)
        goals_p = _path_under(root, studio_paths.GOALS_MD)
        goals_txt = goals_p.read_text(encoding="utf-8", errors="ignore") if goals_p.exists() else ""
        has_goals_cap = bool(
            re.search(r"Daily\s+Budget\s+Cap\s*:?\*?\*?\s*(?:[₹$£€¥]|Rs\.?)?\s*[1-9][0-9,]*(?:\.[0-9]+)?\s*[A-Z]{3}\b", goals_txt, flags=re.IGNORECASE)
        )
        bt_p = _path_under(root, studio_paths.BRAND_TOKENS_JSON)
        has_token_cap = False
        if bt_p.exists():
            try:
                bt_d = json.loads(bt_p.read_text(encoding="utf-8"))
                has_token_cap = bool(float(((bt_d.get("market") or {}).get("daily_budget_cap") or 0)) > 0)
            except Exception:
                has_token_cap = False
        if not has_goals_cap and not has_token_cap and max_daily_spend <= 0 and max_reg_budget <= 0:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "critical",
                    "title": "Paid media daily spend cap is not configured",
                    "detail": "No Daily Budget Cap found in ops/goals.md, brand/brand_tokens.json, or ops/red_flag_rules.json.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Set 'Daily Budget Cap: <amount> <CURRENCY>' in ops/goals.md (or market.daily_budget_cap in brand/brand_tokens.json).",
                }
            )

        spend_mult = float(pm_cfg.get("spend_spike_multiplier", 3.0) or 3.0)
        baseline_daily = float(ah.get("trailing_7d_avg_daily_spend") or 0)
        if baseline_daily > 0 and est_daily >= baseline_daily * spend_mult:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "critical",
                    "title": f"Spend spike alert: daily spend ({est_daily:.2f}) >= {spend_mult:.1f}x baseline ({baseline_daily:.2f})",
                    "detail": "Abrupt daily paid spend jump detected vs trailing 7-day average.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Inspect Meta Ads Manager budget/bid changes immediately.",
                }
            )

        cpa_mult = float(pm_cfg.get("cpa_spike_multiplier", 1.5) or 1.5)
        cur_cpa = float(ah.get("cac_cpa") or 0)
        trailing_cpa = float(ah.get("trailing_cpa") or 0)
        ref_cpa = trailing_cpa if trailing_cpa > 0 else float(ah.get("target_cpa") or 0)
        ref_label = "previous period" if trailing_cpa > 0 else "target"
        if cur_cpa > 0 and ref_cpa > 0 and cur_cpa >= ref_cpa * cpa_mult:
            findings.append(
                {
                    "category": "paid_media",
                    "severity": "high",
                    "title": f"Cost per purchase spike: CPA ({cur_cpa:.2f}) is >= +50% above {ref_label} ({ref_cpa:.2f})",
                    "detail": f"Current CPA {cur_cpa:.2f} exceeds {cpa_mult:.2f}x {ref_label} CPA {ref_cpa:.2f}.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "Strategist",
                    "proposed_fix": "Audit adset targeting, landing page drop-off, and creative CTR.",
                }
            )

        if pm_cfg.get("flag_unapproved_active_campaigns", True):
            active_ids = [str(x).strip() for x in (ah.get("active_campaign_ids") or []) if str(x).strip()]
            if active_ids:
                appr_path = _path_under(root, studio_paths.APPROVALS_CSV)
                appr_rows = ops.read_csv(appr_path) if appr_path.exists() else []
                approved_campaign_ids = set()
                for ar in appr_rows:
                    if str(ar.get("status") or "").strip().lower() != "approve":
                        continue
                    for col in ("work_item", "id", "campaign_id"):
                        val = str(ar.get(col) or "").strip()
                        if val:
                            approved_campaign_ids.add(val)
                unapproved = [cid for cid in active_ids if cid not in approved_campaign_ids]
                if unapproved:
                    findings.append(
                        {
                            "category": "paid_media",
                            "severity": "critical",
                            "title": f"Unapproved ACTIVE Meta campaign(s) detected: {', '.join(unapproved[:5])}",
                            "detail": "Campaign(s) are ACTIVE on Meta without a matching 'Approve' row in ops/approvals.csv.",
                            "owning_pod": "execution-pod",
                            "owner_hat": "CEO",
                            "proposed_fix": "Pause unapproved campaigns in Meta Ads Manager or log explicit human approval in ops/approvals.csv.",
                        }
                    )

    # 3b. Due Queued Instagram Posts reminder (surfaces in BOTH chat pulse and Local HQ) (#23)
    sq_path = _path_under(root, studio_paths.SOCIAL_QUEUE_CSV)
    if sq_path.exists():
        now_utc = dt.datetime.now(dt.timezone.utc)
        due_ig = []
        for srow in ops.read_csv(sq_path):
            if str(srow.get("approval_status") or "").strip() != "IG_QUEUED_FOR_SCHEDULED_TIME":
                continue
            if str(srow.get("ig_post_id") or "").strip():
                continue
            sched_str = str(srow.get("scheduled_time") or "").strip()
            pid = str(srow.get("post_id") or "?")
            due_ig.append(f"{pid} ({sched_str})")
        if due_ig:
            findings.append(
                {
                    "category": "social",
                    "severity": "medium",
                    "title": f"{len(due_ig)} queued Instagram post(s) waiting for publish-due-ig",
                    "detail": f"Queued IG post(s): {', '.join(due_ig[:5])}. Meta API requires running publish-due-ig at scheduled time.",
                    "owning_pod": "execution-pod",
                    "owner_hat": "CEO",
                    "proposed_fix": "Run `python scripts/meta_organic_scheduler.py --action publish-due-ig --post-id <ID> --content-hash <HASH> --confirm-live` when due.",
                }
            )

    # 4. Studio Ops: stale pending approvals
    max_wait_h = float(th.get("studio_ops", {}).get("approval_waiting_max_hours", 48))
    now = dt.datetime.now(dt.timezone.utc)
    for run_json in (root / "outputs").glob("*/RUN.json"):
        try:
            rdata = json.loads(run_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if rdata.get("is_demo"):
            continue
        if rdata.get("status") == "Awaiting-Approval" and rdata.get("updated_at"):
            try:
                upd = dt.datetime.fromisoformat(rdata["updated_at"])
                if upd.tzinfo is None:
                    upd = upd.replace(tzinfo=dt.timezone.utc)
                age_h = (now - upd).total_seconds() / 3600.0
                if age_h > max_wait_h:
                    findings.append(
                        {
                            "category": "studio_ops",
                            "severity": "high",
                            "title": f"Approval waiting >{int(max_wait_h)}h on {rdata.get('work_item_id')}",
                            "detail": f"Run {rdata.get('run_id')} waiting {age_h:.1f}h at Gate {rdata.get('current_gate')}.",
                            "owning_pod": rdata.get("pod", "creative-pod"),
                            "owner_hat": "CEO",
                            "proposed_fix": "Review item in http://localhost:8765 or ops/approvals.csv.",
                        }
                    )
            except ValueError:
                pass

    return findings


def sync_findings(findings: List[Dict[str, str]]) -> Dict[str, Any]:
    rows = ops.read_csv(ops.RED_FLAGS_CSV)
    existing_open = {r["title"]: r for r in rows if r.get("status") == "Open"}
    added = []
    for f in findings:
        if f["title"] in existing_open:
            continue
        rf_id = ops.next_id(rows, "RF")
        row = {
            "id": rf_id,
            "created_at": ops.now_iso(),
            "category": f["category"],
            "severity": f["severity"],
            "title": f["title"],
            "detail": f["detail"],
            "owning_pod": f["owning_pod"],
            "owner_hat": f["owner_hat"],
            "proposed_fix": f["proposed_fix"],
            "status": "Open",
            "resolved_at": "",
        }
        rows.append(row)
        added.append(row)
    ops.write_csv(ops.RED_FLAGS_CSV, ops.RED_FLAG_FIELDS, rows)
    return {
        "open_total": sum(1 for r in rows if r.get("status") == "Open"),
        "newly_added": len(added),
        "open_flags": [r for r in rows if r.get("status") == "Open"],
    }


def render_markdown(summary: Dict[str, Any], env_status: Dict[str, bool]) -> str:
    lines = [
        f"# Studio Health & Red-Flag Report (`{ops.today_iso()}`)",
        "",
        "## Optional Connector Readiness (`.env` — Boolean Only)",
    ]
    for k, ok in env_status.items():
        lines.append(f"- `{k}`: {'Connected' if ok else 'Not configured (optional — copy `.env.example` to `.env` to enable)'}")
    lines.extend(["", f"## Open Red Flags ({summary['open_total']})"])
    if not summary["open_flags"]:
        lines.append("- None — all automated checks passed.")
    else:
        for f in summary["open_flags"]:
            lines.append(
                f"- **{f['id']} [{f['severity'].upper()}]** `{f['title']}` ({f['owning_pod']} / {f['owner_hat']}): "
                f"{f['detail']} — *Fix:* {f['proposed_fix']}"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run read-only Studio Red-Flag Watch")
    parser.add_argument("--mode", default="check", choices=["check", "daily", "audit"])
    parser.add_argument("--out", default="", help="Optional markdown summary output path")
    args = parser.parse_args()

    rules = json.loads(RULES_PATH.read_text(encoding="utf-8")) if RULES_PATH.exists() else {}
    env_status = check_env_presence(rules)
    findings = collect_flags(rules)
    summary = sync_findings(findings)
    summary["env_status"] = env_status
    summary["mode"] = args.mode

    if args.out:
        out_p = Path(args.out) if Path(args.out).is_absolute() else ROOT / args.out
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(render_markdown(summary, env_status), encoding="utf-8")

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
