#!/usr/bin/env python3
"""Centralized Studio Path Configuration (`scripts/paths.py`).

Single source of truth for all shared brand, ops, queue, log, and audit paths
so every script (Shopify, CRO, Analytics, WhatsApp, Social, Meta Ads, Red-Flag Watch)
reads and writes the exact same locations.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Brand & Configuration
BRAND_DIR = ROOT / "brand"
BRAND_TOKENS_JSON = BRAND_DIR / "brand_tokens.json"
PRODUCTS_JSON = BRAND_DIR / "products.json"
SKU_ASSETS_JSON = BRAND_DIR / "sku_assets.json"
COMPLIANCE_RULES_JSON = BRAND_DIR / "compliance_rules.json"
WA_RULES_JSON = BRAND_DIR / "whatsapp_repurchase_rules.json"
WA_SUPPRESSION_CSV = BRAND_DIR / "inputs" / "whatsapp" / "opt_out_suppression.csv"
AUDIO_LICENSES_JSON = BRAND_DIR / "inputs" / "video_editor" / "audio_licenses.json"

# Ops & Governance
OPS_DIR = ROOT / "ops"
GOALS_MD = OPS_DIR / "goals.md"
APPROVALS_CSV = OPS_DIR / "approvals.csv"
BACKLOG_CSV = OPS_DIR / "backlog.csv"
RED_FLAGS_CSV = OPS_DIR / "red_flags.csv"
RED_FLAG_RULES_JSON = OPS_DIR / "red_flag_rules.json"
FEEDBACK_JSONL = OPS_DIR / "feedback_queue.jsonl"
HQ_HTML = OPS_DIR / "hq.html"

# Outputs, Queues & Logs
OUTPUTS_DIR = ROOT / "outputs"
WA_QUEUE_CSV = OUTPUTS_DIR / "whatsapp_repurchase_queue.csv"
WA_SENT_LOG_CSV = OUTPUTS_DIR / "whatsapp_sent_log.csv"
WA_MOCK_LOG_CSV = OUTPUTS_DIR / "whatsapp_mock_log.csv"
WA_SKIPPED_CSV = OUTPUTS_DIR / "whatsapp_skipped_rows.csv"
WA_PREVIEW_HTML = OUTPUTS_DIR / "whatsapp_queue_preview.html"
WA_PLAN_REPORT_MD = OUTPUTS_DIR / "whatsapp_plan_report.md"

SOCIAL_QUEUE_CSV = OUTPUTS_DIR / "social_schedule_queue.csv"
SOCIAL_PREVIEW_HTML = OUTPUTS_DIR / "social_queue_preview.html"

META_CAMPAIGNS_CSV = OUTPUTS_DIR / "meta_campaigns_registry.csv"
ANALYTICS_DIR = OUTPUTS_DIR / "analytics"
ADS_HEALTH_JSON = ANALYTICS_DIR / "latest_ads_health.json"
ADS_HISTORY_JSONL = ANALYTICS_DIR / "ads_health_history.jsonl"

SHOPIFY_AUDIT_MD = OUTPUTS_DIR / "shopify_store_audit.md"
SHOPIFY_DROPOFF_MD = OUTPUTS_DIR / "shopify_dropoff_comparison.md"
SHOPIFY_CRO_SNAPSHOT_PNG = OUTPUTS_DIR / "shopify" / "mobile_cro_snapshot.png"
OUTPUTS_REGISTRY_CSV = OUTPUTS_DIR / "outputs_registry.csv"
STRATEGY_SPY_DIR = OUTPUTS_DIR / "strategy" / "spy"
LOGO_MAIN_PNG = BRAND_DIR / "assets" / "logo" / "logo_main.png"
HUMAN_DIRECTIVES_MD = BRAND_DIR / "memory" / "human_directives.md"
