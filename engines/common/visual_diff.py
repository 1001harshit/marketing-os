#!/usr/bin/env python3
"""Mobile Feed Preview, Safe-Zone Overlay & Side-by-Side v1 <-> v2 Diff Builder."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent.parent


def _load_brand_tokens() -> Dict[str, Any]:
    tokens_path = ROOT / "brand" / "brand_tokens.json"
    if tokens_path.exists():
        try:
            return json.loads(tokens_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _font(size: int) -> ImageFont.ImageFont:
    for p in (
        ROOT / "brand" / "assets" / "fonts" / "Poppins-Bold.ttf",
        ROOT / "brand" / "assets" / "fonts" / "Poppins-Regular.ttf",
        ROOT / "engines" / "video" / "effects" / "fonts" / "Inter.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ):
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def make_mobile_preview(src: Path, out: Path, handle: str = "") -> None:
    tokens = _load_brand_tokens()
    handle = handle or tokens.get("instagram_handle") or "@your_brand"
    colors = tokens.get("colors", {})
    accent = colors.get("brand_accent_gold", "#D9A441")
    dark = colors.get("logo_seal_dark") or colors.get("seal_black", "#14171A")
    warm = colors.get("secondary_packaging_warm", "#E8DFD1")

    im = Image.open(src).convert("RGB")
    target_w = 375
    scale = target_w / im.width
    disp_h = int(round(im.height * scale))
    resized = im.resize((target_w, disp_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (415, disp_h + 150), "#F5EDE0")
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([16, 16, 399, disp_h + 134], radius=22, fill="#FFFFFF", outline=warm, width=2)
    draw.ellipse([30, 28, 60, 58], fill=dark, outline=accent, width=2)
    draw.text((70, 34), handle, fill=dark, font=_font(14))
    canvas.paste(resized, (20, 68))
    draw.text((30, disp_h + 84), "Like · Comment · Save · Shop Now", fill="#4A3F35", font=_font(13))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)


def make_safezone_proof(src: Path, out: Path) -> None:
    im = Image.open(src).convert("RGBA")
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = im.size
    if h > w * 1.4:
        top_y, bot_y = int(h * (185 / 1920)), int(h * (1530 / 1920))
        right_x = int(w * (940 / 1080))
        draw.rectangle([0, 0, w, top_y], fill=(200, 40, 40, 75))
        draw.rectangle([0, bot_y, w, h], fill=(200, 40, 40, 75))
        draw.rectangle([right_x, top_y, w, bot_y], fill=(212, 175, 55, 65))
        draw.rectangle([20, top_y, right_x, bot_y], outline=(34, 139, 34, 220), width=4)
    else:
        pad = int(w * 0.04)
        draw.rectangle([pad, pad, w - pad, h - pad], outline=(34, 139, 34, 220), width=4)
    merged = Image.alpha_composite(im, overlay).convert("RGB")
    out.parent.mkdir(parents=True, exist_ok=True)
    merged.save(out)


def make_v1_v2_diff(v1_path: Path, v2_path: Path, out: Path, note: str = "") -> float:
    tokens = _load_brand_tokens()
    brand_name = tokens.get("brand_name") or "Brand Studio"
    colors = tokens.get("colors", {})
    primary = colors.get("primary_dark", "#1E242B")
    accent = colors.get("brand_accent_gold", "#D9A441")
    dark = colors.get("logo_seal_dark") or colors.get("seal_black", "#14171A")

    i1 = Image.open(v1_path).convert("RGB")
    i2 = Image.open(v2_path).convert("RGB")
    h = 640
    w1 = int(round(i1.width * (h / i1.height)))
    r1 = i1.resize((w1, h), Image.Resampling.LANCZOS)
    r2_matched = i2.resize((w1, h), Image.Resampling.LANCZOS)

    diff = ImageChops.difference(r1, r2_matched)
    arr = np.asarray(diff, dtype=np.float32)
    pct_changed = float(np.mean(np.max(arr, axis=2) > 18) * 100.0)
    heat = Image.new("RGB", (w1, h), dark)
    heat_mask = diff.convert("L").point(lambda v: 255 if v > 18 else 0)
    accent_img = Image.new("RGB", (w1, h), accent)
    heat.paste(accent_img, (0, 0), heat_mask)

    pad = 20
    header_h = 84
    total_w = pad * 4 + w1 * 3
    canvas = Image.new("RGB", (total_w, h + header_h + pad), "#FAF6F0")
    draw = ImageDraw.Draw(canvas)
    draw.text((pad, 16), f"{brand_name} Iteration Diff  |  Changed Pixels: {pct_changed:.1f}%", fill=dark, font=_font(20))
    if note:
        draw.text((pad, 46), f"Note: {note[:110]}", fill="#5C4430", font=_font(15))
    labels = [("v1 (Before)", pad), ("v2 (After)", pad * 2 + w1), ("Changed Mask", pad * 3 + w1 * 2)]
    for lbl, x in labels:
        draw.text((x, header_h - 24), lbl, fill=primary, font=_font(16))
    canvas.paste(r1, (pad, header_h))
    canvas.paste(r2_matched, (pad * 2 + w1, header_h))
    canvas.paste(heat, (pad * 3 + w1 * 2, header_h))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return round(pct_changed, 2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual preview, safe-zone, and v1/v2 diff builder")
    sub = parser.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("mobile-preview")
    pm.add_argument("--src", required=True)
    pm.add_argument("--out", required=True)
    pm.add_argument("--handle", default="")

    ps = sub.add_parser("safezone")
    ps.add_argument("--src", required=True)
    ps.add_argument("--out", required=True)

    pd = sub.add_parser("diff")
    pd.add_argument("--v1", required=True)
    pd.add_argument("--v2", required=True)
    pd.add_argument("--out", required=True)
    pd.add_argument("--note", default="")

    args = parser.parse_args()
    if args.cmd == "mobile-preview":
        make_mobile_preview(Path(args.src), Path(args.out), args.handle)
        print(json.dumps({"ok": True, "out": args.out}))
    elif args.cmd == "safezone":
        make_safezone_proof(Path(args.src), Path(args.out))
        print(json.dumps({"ok": True, "out": args.out}))
    elif args.cmd == "diff":
        pct = make_v1_v2_diff(Path(args.v1), Path(args.v2), Path(args.out), args.note)
        print(json.dumps({"ok": True, "out": args.out, "changed_pct": pct}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
