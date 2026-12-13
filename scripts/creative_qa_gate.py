#!/usr/bin/env python3
"""Deterministic Creative QA Gate (`scripts/creative_qa_gate.py`) — Pass A for `brand_critic` (#19).

Runs objective, code-enforced checks BEFORE any subjective LLM customer-simulation critique:
1. Copy compliance (`compliance_check.py`: banned & needs_evidence claims + SKU cross-check).
2. Placeholder URL/token scan (`example-brand.com`, `Hero Product A`, etc.).
3. Official logo & product asset existence check.
4. Rendered image dimensions & aspect-ratio validation (`1080x1350`, `1080x1080`, `1080x1920`, `1200x628`).
5. Audio license verification when video audio track is specified.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import compliance_check  # noqa: E402
import paths as studio_paths  # noqa: E402

VALID_DIMENSIONS = {
    (1080, 1350),
    (1080, 1080),
    (1080, 1920),
    (1200, 628),
}


def run_deterministic_qa(
    *,
    copy_texts: List[str],
    urls: List[str],
    image_paths: List[str],
    sku_id: str = "",
    audio_track: str = "",
    is_paid_ad: bool = False,
) -> Dict[str, Any]:
    failures: List[str] = []
    warnings: List[str] = []

    # 1. Copy compliance
    violations = compliance_check.check_copy_compliance(copy_texts)
    if sku_id:
        violations.extend(compliance_check.check_sku_claims(copy_texts, sku_id))
    for v in violations:
        failures.append(f"COMPLIANCE [{v['tier'].upper()}:{v['id']}]: {v['reason']}")

    # 2. Placeholder URLs & tokens
    for err in compliance_check.check_urls_not_placeholder(urls):
        failures.append(f"URL_GUARD: {err}")
    if is_paid_ad:
        for err in compliance_check.check_placeholder_tokens(copy_texts):
            failures.append(f"PLACEHOLDER_GUARD: {err}")

    # 3. Official logo presence (hard fail when QA'ing rendered images or when --require-logo is set)
    if studio_paths.BRAND_TOKENS_JSON.exists():
        tok = json.loads(studio_paths.BRAND_TOKENS_JSON.read_text(encoding="utf-8"))
        logo_rel = (tok.get("assets") or {}).get("logo_main", "brand/assets/logo/logo_main.png")
        if not (ROOT / logo_rel).exists():
            msg = f"MISSING_LOGO: Brand logo not found at '{logo_rel}' (drop logo before final creatives)."
            if image_paths or is_paid_ad:
                failures.append(msg)
            else:
                warnings.append(msg)

    # 4. Rendered image dimensions (hard Pass A failure) + Advisory Contrast & Safe-Zone Checks (WARNINGS ONLY, #28)
    for img_p in image_paths:
        p = Path(img_p) if Path(img_p).is_absolute() else ROOT / img_p
        if not p.exists():
            failures.append(f"MISSING_IMAGE: '{img_p}' does not exist.")
            continue
        with Image.open(p) as im:
            if im.size not in VALID_DIMENSIONS:
                failures.append(
                    f"WRONG_IMAGE_SIZE: '{img_p}' is {im.size[0]}x{im.size[1]} "
                    f"(must be one of {sorted(VALID_DIMENSIONS)} — e.g. 1080x1350, 1080x1080, 1080x1920, or 1200x628)."
                )
            # Advisory luminance contrast spread check (warning only — never hard-blocks creative exploration)
            gray = im.convert("L").resize((96, 96))
            vals = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
            if vals:
                lo, hi = min(vals), max(vals)
                if (hi - lo) < 55:
                    warnings.append(
                        f"CONTRAST_WARNING: '{img_p}' has low dynamic luminance range ({hi - lo}/255); "
                        "check mobile headline legibility."
                    )
            # Advisory 9:16 Reels UI safe-zone check (top 185px & bottom 390px covered by IG Reels chrome)
            if im.size == (1080, 1920):
                g_full = im.convert("L")
                top_band = g_full.crop((0, 0, 1080, 185)).resize((48, 12))
                bot_band = g_full.crop((0, 1530, 1080, 1920)).resize((48, 24))
                for lbl, band in (("top 185px", top_band), ("bottom 390px", bot_band)):
                    bvals = list(band.get_flattened_data()) if hasattr(band, "get_flattened_data") else list(band.getdata())
                    if bvals and (max(bvals) - min(bvals)) > 175:
                        warnings.append(
                            f"SAFE_ZONE_WARNING: '{img_p}' has high-contrast detail in the 9:16 Reels UI-covered {lbl} zone; "
                            "verify no essential headline or CTA sits under Instagram UI."
                        )

    # 5. Audio license check
    if audio_track:
        lic_data = json.loads(studio_paths.AUDIO_LICENSES_JSON.read_text(encoding="utf-8")) if studio_paths.AUDIO_LICENSES_JSON.exists() else {}
        tracks = {t.get("filename"): t for t in lic_data.get("tracks", [])}
        rec = tracks.get(Path(audio_track).name)
        if not rec:
            failures.append(f"AUDIO_LICENSE: Track '{audio_track}' is not registered in brand/inputs/video_editor/audio_licenses.json.")
        elif is_paid_ad and not rec.get("paid_ads_allowed"):
            failures.append(f"AUDIO_LICENSE: Track '{audio_track}' is not cleared for paid ads.")

    return {
        "pass_a_ok": len(failures) == 0,
        "failures": failures,
        "warnings": warnings,
        "note": "Pass A is deterministic code verification. Pass B/C (brand_critic) is advisory customer simulation — Human Gate G2 is binding.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic Pass-A Creative QA Gate.")
    parser.add_argument("--copy", action="append", default=[])
    parser.add_argument("--url", action="append", default=[])
    parser.add_argument("--image", action="append", default=[])
    parser.add_argument("--sku-id", default="")
    parser.add_argument("--audio-track", default="")
    parser.add_argument("--paid-ad", action="store_true")
    args = parser.parse_args()

    res = run_deterministic_qa(
        copy_texts=args.copy,
        urls=args.url,
        image_paths=args.image,
        sku_id=args.sku_id,
        audio_track=args.audio_track,
        is_paid_ad=args.paid_ad,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["pass_a_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
