#!/usr/bin/env python3
"""Headless Chromium Storefront & CRO Snapper (`scripts/storefront_cro_check.py`).

Captures mobile `390x844` screenshots via Docker Chromium (`/usr/bin/chromium`)
and summarizes pricing/checkout readiness from `brand/products.json` and
`outputs/shopify/shopify_store_audit.md`.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
import paths as studio_paths  # noqa: E402


def capture_mobile_screenshot(target: str, out_png: Path) -> Dict[str, Any]:
    chromium = shutil.which("chromium") or "/usr/bin/chromium"
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        chromium,
        "--headless",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--window-size=390,844",
        f"--screenshot={out_png}",
        target,
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=45, check=False)
    ok = proc.returncode == 0 and out_png.exists() and out_png.stat().st_size > 1000
    return {"ok": ok, "screenshot": str(out_png), "returncode": proc.returncode}


def build_offline_cro_summary() -> Dict[str, Any]:
    products_path = studio_paths.PRODUCTS_JSON
    audit_path = studio_paths.SHOPIFY_AUDIT_MD
    recs: List[str] = []
    pricing_bugs = 0
    if products_path.exists():
        prods = json.loads(products_path.read_text(encoding="utf-8"))
        pricing_bugs = int(prods.get("pricing_bugs_count", 0) or 0)
        if pricing_bugs > 0:
            recs.append(f"Fix {pricing_bugs} inverted compare-at/pricing bug(s) before sending paid traffic.")
    if audit_path.exists():
        txt = audit_path.read_text(encoding="utf-8", errors="ignore")
        if "taxes_included" in txt and "False" in txt:
            recs.append("Optional checkout polish: review tax-inclusive pricing in Shopify Settings -> Taxes.")
        if "0.0%" in txt or "duplicate" in txt.lower():
            recs.append("Ensure paid traffic links point strictly to canonical SKU URLs (avoid duplicate listings).")
    return {"pricing_bugs": pricing_bugs, "recommendations": recs}


def main() -> int:
    parser = argparse.ArgumentParser(description="Headless Chromium Mobile Storefront CRO Checker")
    parser.add_argument("--url", default="", help="Live storefront/PDP URL to capture")
    parser.add_argument("--html-file", default="", help="Local HTML prototype file to capture")
    parser.add_argument("--out-png", default=str(studio_paths.SHOPIFY_CRO_SNAPSHOT_PNG))
    args = parser.parse_args()

    out_png = Path(args.out_png) if Path(args.out_png).is_absolute() else ROOT / args.out_png
    result: Dict[str, Any] = {"ok": True, "cro_audit": build_offline_cro_summary()}

    target = args.url
    if not target and args.html_file:
        p = Path(args.html_file) if Path(args.html_file).is_absolute() else ROOT / args.html_file
        target = f"file://{p.resolve()}"
    if target:
        result["capture"] = capture_mobile_screenshot(target, out_png)
        result["ok"] = bool(result["capture"]["ok"])

    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
