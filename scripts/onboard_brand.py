#!/usr/bin/env python3
"""Brand Bootstrapper & 6-Pillar Readiness Checker (`scripts/onboard_brand.py`).

Scaffolds a new company's `brand/`, `brand/memory/`, `brand/inputs/`, and `ops/`
workspace inside Docker. Also provides `--status` (6-pillar onboarding readiness)
and `--interactive` Q&A mode. Never asks for or prints API keys — users configure
optional credentials locally by copying `.env.example` to `.env`.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def extract_accent_from_logo(logo_path: Path) -> Optional[str]:
    """Sample dominant non-neutral accent color from brand logo PNG if present (#16)."""
    if not logo_path.exists():
        return None
    try:
        from PIL import Image
        im = Image.open(logo_path).convert("RGBA").resize((64, 64))
        buckets: Dict[Tuple[int, int, int], int] = {}
        for r, g, b, a in im.getdata():
            if a < 128:
                continue
            # Skip near-black, near-white, and flat grey pixels
            mx, mn = max(r, g, b), min(r, g, b)
            if mx < 35 or mn > 225 or (mx - mn) < 28:
                continue
            key = (r // 16 * 16, g // 16 * 16, b // 16 * 16)
            buckets[key] = buckets.get(key, 0) + 1
        if not buckets:
            return None
        best = max(buckets.items(), key=lambda kv: kv[1])[0]
        return f"#{best[0]:02X}{best[1]:02X}{best[2]:02X}"
    except Exception:
        return None


def detect_and_download_google_fonts(website_url: str, fonts_dir: Path) -> Dict[str, Any]:
    """Inspect website HTML for Google Fonts links, download .ttf files, and flag non-Google/paid families (#15)."""
    result: Dict[str, Any] = {"detected_google_families": [], "downloaded_files": [], "paid_or_custom_fonts_notice": []}
    if not website_url or "example-brand.com" in website_url:
        return result
    try:
        from http_client import request_with_retry
        resp = request_with_retry("GET", website_url, timeout=15)
        html_txt = resp.text or ""
        gf_links = re.findall(r'https://fonts\.googleapis\.com/css2?\?[^"\'\s>]+', html_txt)
        families: List[str] = []
        for link in gf_links:
            for fam in re.findall(r"family=([^&:\"]+)", link):
                clean = fam.replace("+", " ").split(":")[0].strip()
                if clean and clean not in families:
                    families.append(clean)
        result["detected_google_families"] = families
        fonts_dir.mkdir(parents=True, exist_ok=True)
        for link in gf_links[:3]:
            css_resp = request_with_retry(
                "GET",
                link.replace("&amp;", "&"),
                headers={"User-Agent": "Mozilla/5.0 (compatible; BrandStudioFontBot/1.0)"},
                timeout=15,
            )
            ttf_urls = re.findall(r"url\((https://fonts\.gstatic\.com/[^)]+\.ttf)\)", css_resp.text or "")
            for idx, u in enumerate(ttf_urls[:4]):
                fname = f"google_font_{idx + 1}_{os.path.basename(u.split('?')[0])}"
                out_f = fonts_dir / fname
                f_resp = request_with_retry("GET", u, timeout=15)
                if f_resp.ok and len(f_resp.content) > 1000:
                    out_f.write_bytes(f_resp.content)
                    result["downloaded_files"].append(fname)
        # Flag @font-face custom/paid fonts hosted outside Google Fonts
        custom_faces = re.findall(r"font-family:\s*['\"]?([A-Za-z0-9\s\-]+)['\"]?", html_txt)
        for cf in dict.fromkeys(c.strip() for c in custom_faces):
            if cf and cf.lower() not in {"sans-serif", "serif", "monospace", "inherit", "system-ui"} and cf not in families:
                result["paid_or_custom_fonts_notice"].append(cf)
    except Exception:
        pass
    return result


def _check_env_booleans() -> Dict[str, bool]:
    """Check whether optional API keys are populated in .env (boolean only, never reads/prints values)."""
    env_path = ROOT / ".env"
    present: Dict[str, bool] = {}
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                val = v.strip().strip('"').strip("'")
                present[k.strip()] = bool(val) and not val.startswith(("your_", "apify_api_YOUR")) and val != "act_"
    return {
        "meta_api": bool(present.get("META_ACCESS_TOKEN") or os.environ.get("META_ACCESS_TOKEN")),
        "shopify_api": bool(
            present.get("SHOPIFY_ADMIN_TOKEN")
            or present.get("SHOPIFY_CLIENT_ID")
            or os.environ.get("SHOPIFY_ADMIN_TOKEN")
            or os.environ.get("SHOPIFY_CLIENT_ID")
        ),
        "apify_api": bool(present.get("APIFY_TOKEN") or os.environ.get("APIFY_TOKEN")),
        "whatsapp_api": bool(present.get("WHATSAPP_CLOUD_TOKEN") or os.environ.get("WHATSAPP_CLOUD_TOKEN")),
    }


def compute_onboarding_status() -> Dict[str, Any]:
    tokens_path = ROOT / "brand" / "brand_tokens.json"
    tokens: Dict[str, Any] = {}
    if tokens_path.exists():
        try:
            tokens = json.loads(tokens_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    brand_name = tokens.get("brand_name", "Your Brand")
    website = tokens.get("website", "https://example-brand.com")
    market = tokens.get("market") or {}
    compliance = tokens.get("compliance") or {}
    missing_market_or_compliance = [
        k
        for k, v in (
            ("country_iso2", market.get("country_iso2") or tokens.get("default_country")),
            ("calling_code", market.get("calling_code") or tokens.get("default_country_code")),
            ("timezone", market.get("timezone")),
            ("currency_code", market.get("currency_code") or tokens.get("currency_code")),
            ("currency_symbol", market.get("currency_symbol") or tokens.get("currency_symbol")),
            ("compliance_category", compliance.get("category") or tokens.get("compliance_category")),
        )
        if not str(v or "").strip()
    ]
    is_configured = (
        brand_name not in ("", "Your Brand", "Acme Care")
        and "example-brand.com" not in website
        and not missing_market_or_compliance
    )

    logo_ok = (ROOT / "brand" / "assets" / "logo" / "logo_main.png").exists()
    product_files = [
        p for p in (ROOT / "brand" / "assets" / "products").rglob("*")
        if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ] if (ROOT / "brand" / "assets" / "products").exists() else []
    video_inputs = [
        p for p in (ROOT / "brand" / "inputs" / "video_editor").rglob("*")
        if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".mp3", ".wav"}
    ] if (ROOT / "brand" / "inputs" / "video_editor").exists() else []
    font_files = [
        p for p in (ROOT / "brand" / "assets" / "fonts").rglob("*")
        if p.is_file() and p.suffix.lower() in {".ttf", ".otf"}
    ] if (ROOT / "brand" / "assets" / "fonts").exists() else []
    review_drops = [
        p for p in (ROOT / "brand" / "inputs" / "social_and_copy" / "customer_reviews").rglob("*")
        if p.is_file() and not p.name.startswith(".")
    ] if (ROOT / "brand" / "inputs" / "social_and_copy" / "customer_reviews").exists() else []

    env_bools = _check_env_booleans()

    return {
        "is_configured": is_configured,
        "missing_required_fields": missing_market_or_compliance,
        "brand_name": brand_name,
        "website": website,
        "instagram_handle": tokens.get("instagram_handle", "@your_brand"),
        "pillars": {
            "1_visual_assets": {"logo_present": logo_ok, "product_images_count": len(product_files), "video_audio_inputs_count": len(video_inputs)},
            "2_digital_presence": {"website_configured": "example-brand.com" not in website, "instagram_configured": tokens.get("instagram_handle", "@your_brand") != "@your_brand"},
            "3_fonts_and_design_system": {"custom_fonts_count": len(font_files), "design_md_exists": (ROOT / "brand" / "DESIGN.md").exists()},
            "4_reviews_and_voc": {"review_files_dropped": len(review_drops), "reviews_md_exists": (ROOT / "brand" / "reviews.md").exists()},
            "5_marketing_and_store_apis": env_bools,
            "6_voice_language_symbols": {
                "language": tokens.get("language", "English"),
                "signature_symbol": tokens.get("signature_symbol", ""),
                "voice_md_exists": (ROOT / "brand" / "VOICE.md").exists(),
            },
        },
        "env_setup_note": "Copy .env.example to .env locally to enable Meta/Shopify/Apify/WhatsApp connectors. Never paste API keys in chat.",
    }


PLACEHOLDER_BRAND_NAMES = {"", "your brand", "acme care", "example brand"}
PLACEHOLDER_DOMAINS = ("example-brand.com", "your-store.myshopify.com", "yourbrand.com")
PLACEHOLDER_PHONES = {"+1 555-010-0000", "555-010-0000", "15550100000"}


def validate_required_onboarding_fields(args: argparse.Namespace) -> None:
    """Enforce required brand identity, market & compliance inputs (blocks placeholders; allows empty optional channels)."""
    missing: List[str] = []
    bname = (getattr(args, "brand_name", "") or "").strip()
    if bname.lower() in PLACEHOLDER_BRAND_NAMES:
        missing.append("--brand-name (real brand name — placeholder 'Your Brand' is refused)")

    website = (getattr(args, "website", "") or "").strip()
    if website and any(d in website.lower() for d in PLACEHOLDER_DOMAINS):
        missing.append("--website (placeholder domain 'example-brand.com' refused; pass real URL or leave blank if social/WhatsApp-only)")

    ig_raw = (getattr(args, "instagram", "") or "").strip()
    if ig_raw.lower() in {"@your_brand", "your_brand"}:
        missing.append("--instagram (placeholder '@your_brand' refused; pass real handle or leave blank)")

    phone_raw = (getattr(args, "phone", "") or "").strip()
    if phone_raw in PLACEHOLDER_PHONES:
        missing.append("--phone (placeholder '+1 555-010-0000' refused; pass real phone or leave blank)")

    if not website and not ig_raw and not phone_raw:
        missing.append("at least one brand channel (--website OR --instagram OR --phone)")

    if not re.match(r"^[A-Za-z]{2}$", (args.country_iso2 or "").strip()):
        missing.append("--country-iso2 (2-letter ISO code, e.g. IN, US, GB)")
    if not re.sub(r"\D", "", args.calling_code or ""):
        missing.append("--calling-code (digits without '+', e.g. 91, 1, 44)")
    if not (args.timezone or "").strip():
        missing.append("--timezone (valid IANA timezone, e.g. Asia/Kolkata, America/New_York)")
    if not re.match(r"^[A-Za-z]{3}$", (args.currency_code or "").strip()):
        missing.append("--currency-code (3-letter ISO-4217 code, e.g. INR, USD, GBP)")
    if not (args.currency_symbol or "").strip():
        missing.append("--currency-symbol (e.g. ₹, $, £)")
    if not (args.compliance_category or "").strip():
        missing.append("--compliance-category (skincare_haircare|supplements_wellness|food_beverage|apparel_general|saas_digital|other)")
    if missing:
        raise ValueError(
            "Onboarding refused — missing or placeholder required fields (zero silent defaults allowed): "
            + "; ".join(missing)
            + ". Ask the user in chat for these values and pass them to onboard_brand.py."
        )
    try:
        ZoneInfo(args.timezone.strip())
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid IANA timezone '{args.timezone}'. Example: 'Asia/Kolkata' or 'America/New_York'.") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap or check a brand workspace in Brand Marketing Studio.")
    parser.add_argument("--status", action="store_true", help="Print JSON 6-pillar onboarding readiness status and exit")
    parser.add_argument("--interactive", action="store_true", help="Prompt interactively for brand details (never asks for API keys)")
    parser.add_argument("--brand-name", default="", help="Brand display name (REQUIRED — no placeholder)")
    parser.add_argument("--tagline", default="", help="Optional brand tagline")
    parser.add_argument("--website", default="", help="Brand website URL (optional if running on Instagram/WhatsApp only)")
    parser.add_argument("--instagram", default="", help="Brand Instagram handle or URL (optional if website or phone given)")
    parser.add_argument("--facebook", default="", help="Brand Facebook page URL")
    parser.add_argument("--youtube", default="", help="Brand YouTube channel URL")
    parser.add_argument("--pinterest", default="", help="Brand Pinterest profile URL")
    parser.add_argument("--linkedin", default="", help="Brand LinkedIn page URL")
    parser.add_argument("--tiktok", default="", help="Brand TikTok profile URL")
    parser.add_argument("--phone", default="", help="WhatsApp / Customer support phone (optional unless using WhatsApp)")
    parser.add_argument("--welcome-coupon", default="", help="Optional welcome discount code (leave blank if none)")
    parser.add_argument("--language", default="", help="Primary brand language/dialect (e.g., English, Hinglish, Bilingual)")
    parser.add_argument("--signature-symbol", default="", help="Signature brand symbol, seal, or motif description")
    parser.add_argument("--primary-color", "--primary-bg", dest="primary_bg", default="#1E242B", help="Primary dark background hex")
    parser.add_argument("--card-bg", default="#2B3440", help="Card surface background hex")
    parser.add_argument("--accent-color", default="#D9A441", help="Accent/border hex")
    parser.add_argument("--secondary-color", "--kraft-color", dest="secondary_color", default="#E8DFD1", help="Packaging/secondary warm hex")
    parser.add_argument("--seal-black", default="#14171A", help="Dark badge/footer hex")
    parser.add_argument("--currency-symbol", default="", help="Currency symbol (e.g. $, ₹, £ — asked at onboarding, no silent default)")
    parser.add_argument("--currency-code", default="", help="ISO 4217 currency code (e.g. INR, USD, GBP)")
    parser.add_argument("--country-iso2", "--default-country", dest="country_iso2", default="", help="ISO-2 target market country code (e.g. IN, US, GB — required)")
    parser.add_argument("--calling-code", default="", help="Country calling code digits without '+' (e.g. 91, 1, 44 — required for local WhatsApp numbers)")
    parser.add_argument("--timezone", default="", help="Valid IANA timezone (e.g. Asia/Kolkata, America/New_York — required)")
    parser.add_argument("--daily-budget-cap", type=float, default=0.0, help="Max daily paid media budget cap in brand currency")
    parser.add_argument(
        "--compliance-category",
        default="",
        choices=["", "skincare_haircare", "supplements_wellness", "food_beverage", "apparel_general", "saas_digital", "other"],
        help="Industry compliance category (asked at onboarding — zero silent default)",
    )
    parser.add_argument("--compliance-region", default="", help="Regulatory region(s), e.g. 'India/ASCI', 'US/FTC', 'UK/ASA', 'EU'")
    parser.add_argument("--verified-claims", default="", help="Comma-separated evidence-backed claims you hold certificates for (e.g. 'dermatologically tested')")
    parser.add_argument("--banned-claims", default="", help="Comma-separated custom words/phrases this brand must NEVER use")
    parser.add_argument("--avg-price", type=float, default=0.0, help="Average selling price per order/SKU (for unit economics)")
    parser.add_argument("--avg-cogs", type=float, default=0.0, help="Average product cost / COGS per order")
    parser.add_argument("--avg-shipping", type=float, default=0.0, help="Average shipping/fulfillment cost per order")
    parser.add_argument("--rto-pct", type=float, default=-1.0, help="Expected COD/RTO/return rate % (0-80)")
    parser.add_argument("--repeat-rate-pct", type=float, default=-1.0, help="Expected customer repeat purchase rate %")
    parser.add_argument("--free-shipping-threshold", type=float, default=0.0, help="Free-shipping threshold")
    parser.add_argument("--design-style", default="editorial_clean", choices=["editorial_clean", "dark_glow"], help="Default social card visual style")
    parser.add_argument("--fetch-web-fonts", action="store_true", help="Detect & download Google Fonts from --website into brand/assets/fonts/")
    parser.add_argument("--reset-brand", action="store_true", help="Overwrite brand_tokens.json with new brand settings")
    args = parser.parse_args()

    if args.status:
        print(json.dumps(compute_onboarding_status(), indent=2))
        return 0

    if args.interactive:
        print("=== Brand Marketing Studio — Interactive Brand Bootstrapper ===")
        print("(Note: Optional API keys are NEVER entered here. Copy .env.example -> .env locally.)\n")
        args.brand_name = input(f"Brand Name [{args.brand_name}]: ").strip() or args.brand_name
        args.tagline = input(f"Tagline [{args.tagline}]: ").strip() or args.tagline
        args.website = input(f"Website URL [{args.website}]: ").strip() or args.website
        args.instagram = input(f"Instagram Handle [{args.instagram}]: ").strip() or args.instagram
        args.country_iso2 = input("Target Country ISO-2 (e.g. IN, US, GB — REQUIRED): ").strip().upper() or args.country_iso2
        args.calling_code = re.sub(r"\D", "", input("Phone Calling Code digits (e.g. 91, 1, 44 — REQUIRED): ").strip() or args.calling_code)
        args.timezone = input("IANA Timezone (e.g. Asia/Kolkata, America/New_York — REQUIRED): ").strip() or args.timezone
        args.currency_code = input("Currency Code (e.g. INR, USD, GBP — REQUIRED): ").strip().upper() or args.currency_code
        args.currency_symbol = input("Currency Symbol (e.g. ₹, $, £ — REQUIRED): ").strip() or args.currency_symbol
        raw_cap = input("Daily Paid Ad Budget Cap (numeric, optional): ").strip()
        if raw_cap:
            args.daily_budget_cap = float(raw_cap)
        raw_price = input("Average Product/Order Price (for unit economics, optional): ").strip()
        if raw_price:
            args.avg_price = float(raw_price)
        raw_cogs = input("Average Product COGS (optional): ").strip()
        if raw_cogs:
            args.avg_cogs = float(raw_cogs)
        raw_ship = input("Average Shipping Cost (optional): ").strip()
        if raw_ship:
            args.avg_shipping = float(raw_ship)
        raw_rto = input("Expected COD/RTO/Return % (optional): ").strip()
        if raw_rto:
            args.rto_pct = float(raw_rto)
        raw_rep = input("Expected Repeat Purchase Rate % (optional): ").strip()
        if raw_rep:
            args.repeat_rate_pct = float(raw_rep)
        args.compliance_category = (
            input("Industry Compliance Category (skincare_haircare / supplements_wellness / food_beverage / apparel_general / saas_digital / other — REQUIRED): ").strip()
            or args.compliance_category
        )
        args.compliance_region = input("Regulatory Region (e.g. India/ASCI, US/FTC, UK/ASA, EU): ").strip() or args.compliance_region
        args.verified_claims = input("Documented / Certificate-Backed Claims on file (comma-separated, optional): ").strip() or args.verified_claims
        args.banned_claims = input("Custom Banned Words/Claims to block (comma-separated, optional): ").strip() or args.banned_claims
        args.reset_brand = True

    if args.timezone:
        try:
            ZoneInfo(args.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid IANA timezone '{args.timezone}'. Example: 'Asia/Kolkata' or 'America/New_York'.") from exc

    dirs = [
        "brand/assets/logo",
        "brand/assets/fonts",
        "brand/assets/packaging_hd",
        "brand/assets/products",
        "brand/assets/creatives",
        "brand/memory",
        "brand/inputs/ceo",
        "brand/inputs/strategist/competitor_notes",
        "brand/inputs/graphic_designer/new_packaging",
        "brand/inputs/graphic_designer/new_cutouts_or_photos",
        "brand/inputs/graphic_designer/new_fonts",
        "brand/inputs/graphic_designer/reference_designs",
        "brand/inputs/video_editor/b_roll_clips",
        "brand/inputs/video_editor/reference_reels",
        "brand/inputs/video_editor/audio_tracks",
        "brand/inputs/video_editor/overlays_or_transitions",
        "brand/inputs/social_and_copy/customer_reviews",
        "brand/inputs/social_and_copy/past_captions",
        "brand/inputs/social_and_copy/competitor_screenshots",
        "brand/inputs/paid_ads/sku_price_sheets",
        "brand/inputs/paid_ads/winning_ad_refs",
        "brand/inputs/whatsapp",
        "ops",
        "outputs",
        "outputs/onboarding",
        "scratch/.pip-cache",
    ]
    for d in dirs:
        (ROOT / d).mkdir(parents=True, exist_ok=True)

    tokens_path = ROOT / "brand" / "brand_tokens.json"
    existing_unconfigured = True
    if tokens_path.exists():
        try:
            _existing = json.loads(tokens_path.read_text(encoding="utf-8"))
            _mkt = _existing.get("market") or {}
            _cmp = _existing.get("compliance") or {}
            existing_unconfigured = not all(
                str(v or "").strip()
                for v in (
                    _mkt.get("country_iso2") or _existing.get("default_country"),
                    _mkt.get("calling_code") or _existing.get("default_country_code"),
                    _mkt.get("timezone"),
                    _mkt.get("currency_code") or _existing.get("currency_code"),
                    _mkt.get("currency_symbol") or _existing.get("currency_symbol"),
                    _cmp.get("category") or _existing.get("compliance_category"),
                )
            )
        except Exception:
            existing_unconfigured = True

    if not tokens_path.exists() or args.reset_brand or existing_unconfigured:
        validate_required_onboarding_fields(args)
        ig_raw = (args.instagram or "").strip()
        if not ig_raw:
            ig_handle, ig_url = "", ""
        else:
            ig_handle = ig_raw if ig_raw.startswith("@") else (
                "@" + ig_raw.rstrip("/").split("/")[-1] if "instagram.com/" in ig_raw else f"@{ig_raw.lstrip('@')}"
            )
            ig_url = ig_raw if ig_raw.startswith("http") else f"https://www.instagram.com/{ig_handle.lstrip('@')}"
        logo_accent = extract_accent_from_logo(ROOT / "brand" / "assets" / "logo" / "logo_main.png")
        resolved_accent = logo_accent if (logo_accent and args.accent_color == "#D9A441") else args.accent_color
        web_fonts = detect_and_download_google_fonts(args.website, ROOT / "brand" / "assets" / "fonts") if (args.fetch_web_fonts and args.website) else {}
        web_domain = args.website.replace("https://", "").replace("http://", "").strip("/").split("/")[0] if args.website else ""
        tokens = {
            "brand_name": args.brand_name,
            "brand_logotype": args.brand_name,
            "tagline": args.tagline,
            "website": args.website,
            "instagram_handle": ig_handle,
            "instagram": ig_url,
            "socials": {
                "website": args.website,
                "storefront": args.website,
                "instagram": ig_url,
                "facebook": args.facebook,
                "youtube": args.youtube,
                "pinterest": args.pinterest,
                "linkedin": args.linkedin,
                "tiktok": args.tiktok,
            },
            "market": {
                "country_iso2": args.country_iso2.strip().upper(),
                "calling_code": re.sub(r"\D", "", args.calling_code or ""),
                "timezone": args.timezone.strip(),
                "currency_code": args.currency_code.strip().upper(),
                "currency_symbol": args.currency_symbol.strip(),
                "daily_budget_cap": args.daily_budget_cap if args.daily_budget_cap > 0 else None,
            },
            "compliance": {
                "category": args.compliance_category.strip(),
                "regulatory_region": args.compliance_region.strip(),
                "verified_claims": [c.strip() for c in (args.verified_claims or "").split(",") if c.strip()],
                "custom_banned_claims": [c.strip() for c in (args.banned_claims or "").split(",") if c.strip()],
            },
            "compliance_category": args.compliance_category.strip(),
            "language": args.language,
            "default_country": args.country_iso2.strip().upper(),
            "default_country_code": re.sub(r"\D", "", args.calling_code or ""),
            "design_style": args.design_style,
            "signature_symbol": args.signature_symbol,
            "email": f"hello@{web_domain}" if web_domain else "",
            "whatsapp_phone": args.phone,
            "phone_whatsapp": args.phone,
            "currency_symbol": args.currency_symbol.strip(),
            "currency_code": args.currency_code.strip().upper(),
            "free_shipping_threshold": args.free_shipping_threshold if args.free_shipping_threshold > 0 else None,
            "welcome_coupon": (args.welcome_coupon or "").strip(),
            "colors": {
                "logo_seal_dark": args.seal_black,
                "brand_accent_gold": resolved_accent,
                "secondary_packaging_warm": args.secondary_color,
                "primary_dark": args.primary_bg,
                "card_surface": args.card_bg,
                "studio_sand_beige": args.secondary_color,
                "seal_black": args.seal_black,
                "white": "#FFFFFF",
                "crisp_white": "#FFFFFF",
            },
            "layout_tokens": {
                "corner_radius": 20,
                "border_width": 2,
                "type_scale": 1.0,
            },
            "palettes": {
                "primary_dark": {
                    "label": "Deep Brand Primary & Accent",
                    "bg": args.primary_bg,
                    "card": args.card_bg,
                    "accent": resolved_accent,
                    "accent_light": "#F3E5AB",
                    "seal_bg": args.seal_black,
                    "text": "#FFFFFF",
                    "text_muted": "#E2EEE7",
                    "danger": "#BE3732",
                    "danger_card": "#3A1614",
                },
                "warm_sand": {
                    "label": "Warm Studio Sand & Espresso",
                    "bg": args.secondary_color,
                    "card": args.seal_black,
                    "accent": resolved_accent,
                    "accent_light": "#F3E5AB",
                    "seal_bg": args.seal_black,
                    "text": "#FFFFFF",
                    "text_muted": args.secondary_color,
                    "danger": "#BE3732",
                    "danger_card": "#3A1614",
                },
                "editorial_light": {
                    "label": "Clean Studio Ivory & Charcoal",
                    "bg": "#F4F1EA",
                    "card": args.primary_bg,
                    "accent": resolved_accent,
                    "accent_light": "#F5E7C4",
                    "seal_bg": args.seal_black,
                    "text": "#FFFFFF",
                    "text_muted": "#2B3440",
                    "danger": "#BE3732",
                    "danger_card": "#3A1614",
                },
            },
            "typography": {
                "packaging_serif_font": "Playfair Display, Cormorant Garamond, Georgia, serif",
                "heading_font": "Montserrat, Poppins, Inter, sans-serif",
                "body_font": "Inter, Poppins, sans-serif",
                "heading_serif": "Playfair Display",
                "body_sans": "Inter",
                "role_files": {},
                "web_fonts_detected": web_fonts,
            },
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        }
        tokens_path.write_text(json.dumps(tokens, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[OK] Wrote {tokens_path}")

    # Persist onboarding unit economics into brand/products.json (store_unit_economics)
    has_ue_input = any([
        args.avg_price > 0,
        args.avg_cogs > 0,
        args.avg_shipping > 0,
        args.rto_pct >= 0,
        args.repeat_rate_pct >= 0,
    ])
    if has_ue_input:
        prod_path = ROOT / "brand" / "products.json"
        pdata: Dict[str, Any] = json.loads(prod_path.read_text(encoding="utf-8")) if prod_path.exists() else {"products": []}
        ue = dict(pdata.get("store_unit_economics") or {})
        if args.avg_price > 0:
            ue["avg_price"] = round(args.avg_price, 2)
        if args.avg_cogs > 0:
            ue["avg_cogs"] = round(args.avg_cogs, 2)
        if args.avg_shipping > 0:
            ue["default_shipping_cost"] = round(args.avg_shipping, 2)
        if args.rto_pct >= 0:
            ue["target_rto_pct"] = round(args.rto_pct, 2)
        if args.repeat_rate_pct >= 0:
            ue["repeat_rate_pct"] = round(args.repeat_rate_pct, 2)
        if args.avg_price > 0 and args.avg_cogs > 0:
            ship = max(0.0, args.avg_shipping)
            contrib = max(0.0, args.avg_price - args.avg_cogs - ship)
            ue["gross_margin_pct"] = round((contrib / args.avg_price) * 100.0, 2)
        pdata["store_unit_economics"] = ue
        prod_path.write_text(json.dumps(pdata, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[OK] Saved store_unit_economics into {prod_path}")

    # Persist onboarding compliance settings into brand/compliance_rules.json (zero silent category fallback)
    if args.compliance_category or args.compliance_region or args.verified_claims or args.banned_claims:
        cr_path = ROOT / "brand" / "compliance_rules.json"
        if cr_path.exists():
            cr = json.loads(cr_path.read_text(encoding="utf-8"))
            if args.compliance_category:
                cr["default_category"] = args.compliance_category.strip()
            if args.compliance_region:
                cr["brand_regulatory_region"] = args.compliance_region.strip()
            if args.verified_claims:
                cr["brand_verified_claims"] = [c.strip() for c in args.verified_claims.split(",") if c.strip()]
            if args.banned_claims:
                existing_bp = list(cr.get("banned_phrases") or [])
                for b in [x.strip() for x in args.banned_claims.split(",") if x.strip()]:
                    if b not in existing_bp:
                        existing_bp.append(b)
                cr["banned_phrases"] = existing_bp
            cr_path.write_text(json.dumps(cr, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[OK] Updated brand compliance rules in {cr_path}")

    reg_path = ROOT / "outputs" / "outputs_registry.csv"
    if not reg_path.exists():
        headers = [
            "created_at", "sku_id", "product_name", "campaign_folder",
            "asset_type", "option_or_variation", "aspect_ratio", "resolution",
            "engine", "local_file_path", "canva_design_id", "canva_view_url",
            "canva_edit_url", "prompt_or_notes",
        ]
        with reg_path.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(headers)
        print(f"[OK] Initialized {reg_path}")

    print("\n=== Next Steps (6-Pillar Onboarding) ===")
    print("1. Drop logo in brand/assets/logo/logo_main.png & product photos/videos in brand/inputs/.")
    print("2. Drop customer reviews in brand/inputs/social_and_copy/customer_reviews/ & past captions in past_captions/.")
    print("3. Optional APIs: copy .env.example to .env locally (NEVER paste API keys in chat).")
    print("4. Open in Gemini/Antigravity, Claude Code, or Codex and say 'start' or 'onboard my brand'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
