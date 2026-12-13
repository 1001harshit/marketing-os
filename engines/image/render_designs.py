"""Token-driven, modular social design renderer with 6 distinct JSON layout families, advisory variety suggestions (no lockout), reference-image/Reel mood extraction, and 21px font floor."""
from __future__ import annotations

import argparse
import colorsys
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from engines.common.brand import load_brand_meta, load_palette, load_sku, load_tokens, resolve_hero_and_bgs
from engines.common.copy_schema import load_copy
from engines.common.fonts import get_font
from engines.common.layout import (
    IMAGE_ASPECTS,
    aspect_suffix,
    draw_centered_card,
    draw_centered_text,
    draw_check_badge,
    draw_cross_badge,
    fit_aspect_box,
    make_circular_badge_from_file,
    make_circular_crop,
    paste_centered,
    paste_centered_shadow,
    safe_zone,
)

MIN_FONT_PX = 21
TEMPLATES_JSON = Path(__file__).resolve().parent / "templates" / "layouts.json"
CONTENT_LOG_MD = Path(__file__).resolve().parent.parent.parent / "brand" / "memory" / "content_log.md"

DEFAULT_CROP_BOXES: List[Tuple[float, float, float, float]] = [
    (0.0, 0.0, 0.22, 0.22),
    (0.08, 0.28, 0.24, 0.44),
    (0.40, 0.80, 0.60, 0.98),
    (0.75, 0.0, 0.99, 0.22),
]


def _sized_font(px: float, bold: Any = False, serif: bool = False, type_scale: float = 1.0):
    """Enforce >= MIN_FONT_PX (21px) mobile legibility floor across all rendered text (#18)."""
    clamped = max(MIN_FONT_PX, int(round(px * type_scale)))
    return get_font(clamped, bold=bold, serif=serif)


def _is_light_bg(rgb_tuple: Tuple[int, ...]) -> bool:
    r, g, b = rgb_tuple[:3]
    return (0.299 * r + 0.587 * g + 0.114 * b) > 170


def _tint_rgba(rgba: Tuple[int, ...], alpha: int) -> Tuple[int, int, int, int]:
    return (rgba[0], rgba[1], rgba[2], alpha)


def _transparent(pal: Dict[str, Any]) -> Tuple[int, int, int, int]:
    bg = pal["bg"]
    return (bg[0], bg[1], bg[2], 0)


def load_layout_families() -> Dict[str, Any]:
    if TEMPLATES_JSON.exists():
        return json.loads(TEMPLATES_JSON.read_text(encoding="utf-8"))
    return {"enforce_lockout": False, "advisory_avoid_repeat_last_n_posts": 5, "min_font_px": MIN_FONT_PX, "families": []}


def _extract_recent_layout_ids(content_log_path: Path, last_n_posts: int, known_ids: List[str]) -> List[str]:
    """Read the last N logged post rows from brand/memory/content_log.md and find layout IDs mentioned."""
    if last_n_posts <= 0 or not content_log_path.exists():
        return []
    raw_lines = [
        ln.strip()
        for ln in content_log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    # Keep markdown table data rows (skip header/separator rows) or bullet log entries
    post_rows = [
        ln for ln in raw_lines
        if not ln.startswith("|---")
        and not ln.startswith("| ---")
        and not ln.lower().startswith("| date")
        and not ln.lower().startswith("| post")
    ]
    recent_slice = "\n".join(post_rows[-last_n_posts:]).lower()
    return [fid for fid in known_ids if fid.lower() in recent_slice]


def suggest_layout_families(
    requested_families: Optional[List[str]] = None,
    avoid_repeat_last_n: Optional[int] = None,
    content_log_path: Path = CONTENT_LOG_MD,
) -> Dict[str, Any]:
    """Advisory variety helper (NEVER locks out user/AI choice).

    Returns fresh layout suggestions not used in the last N logged posts and an
    advisory notice if a requested layout appeared in the last N posts.
    """
    cfg = load_layout_families()
    families = cfg.get("families") or []
    known_ids = [f["id"] for f in families if f.get("id")]
    window_n = int(avoid_repeat_last_n if avoid_repeat_last_n is not None else cfg.get("advisory_avoid_repeat_last_n_posts", 5))
    recently_used = _extract_recent_layout_ids(content_log_path, window_n, known_ids)
    fresh = [fid for fid in known_ids if fid not in recently_used]
    req = [r.strip() for r in (requested_families or []) if r.strip()]
    overlap = [r for r in req if r in recently_used]
    advisory = ""
    if overlap and fresh:
        advisory = (
            f"Advisory variety note: {', '.join(overlap)} was used within the last {window_n} post(s). "
            f"Honoring your selection as requested; for visual variety on upcoming posts consider: {', '.join(fresh[:3])}."
        )
    return {
        "window_posts": window_n,
        "recently_used": recently_used,
        "fresh_suggestions": fresh or known_ids,
        "requested": req,
        "advisory_note": advisory,
    }


def pick_layout_family(requested_family: str = "", content_log_path: Path = CONTENT_LOG_MD) -> Dict[str, Any]:
    """Resolve a layout family by ID (honoring explicit choice) or pick a fresh suggestion."""
    cfg = load_layout_families()
    families = cfg.get("families") or []
    if not families:
        return {"id": "hero_editorial", "renderer": "hero_editorial", "style": "editorial_clean"}
    if requested_family:
        hit = next((f for f in families if f.get("id") == requested_family), None)
        if hit:
            return hit
        valid = ", ".join(f["id"] for f in families)
        raise ValueError(f"Unknown layout family '{requested_family}'. Available families: {valid}")
    sug = suggest_layout_families(content_log_path=content_log_path)
    first_fresh = (sug.get("fresh_suggestions") or [families[0]["id"]])[0]
    return next((f for f in families if f["id"] == first_fresh), families[0])


def _load_reference_frame(ref_path: str) -> Image.Image:
    """Load an image OR extract a mid-clip keyframe from a trending Reel video (.mp4/.mov/.mkv)."""
    p = Path(ref_path)
    if not p.exists():
        raise FileNotFoundError(f"Reference style file not found: {ref_path}")
    if p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm", ".avi"}:
        try:
            import cv2  # type: ignore
        except ImportError as exc:
            raise RuntimeError("Video reference extraction requires OpenCV (cv2) inside Docker.") from exc
        cap = cv2.VideoCapture(str(p))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total > 2:
                cap.set(cv2.CAP_PROP_POS_FRAMES, total // 2)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError(f"Could not read frame from reference video: {ref_path}")
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            return Image.fromarray(rgb, mode="RGB")
        finally:
            cap.release()
    return Image.open(p).convert("RGB")


def extract_reference_style(ref_path: str) -> Dict[str, Any]:
    """Extract mood, light/dark surface cue, saturation accent, and suggested layout from a reference image or Reel."""
    img = _load_reference_frame(ref_path).resize((96, 96), Image.LANCZOS)
    pixels = list(img.get_flattened_data()) if hasattr(img, "get_flattened_data") else list(img.getdata())
    w_s, h_s = img.size

    # Border pixels approximate background canvas luminance; full frame gives contrast & accent
    border_lums: List[float] = []
    all_lums: List[float] = []
    best_sat = -1.0
    best_accent = (pixels[0][0], pixels[0][1], pixels[0][2])
    warm_sum = 0.0

    for idx, (r, g, b) in enumerate(pixels):
        x, y = idx % w_s, idx // w_s
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        all_lums.append(lum)
        if x < 10 or x >= w_s - 10 or y < 10 or y >= h_s - 10:
            border_lums.append(lum)
        warm_sum += float(r - b)
        _, sat, val = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        if 0.22 <= val <= 0.95 and sat > best_sat:
            best_sat = sat
            best_accent = (r, g, b)

    avg_border_lum = sum(border_lums) / max(len(border_lums), 1)
    avg_lum = sum(all_lums) / max(len(all_lums), 1)
    variance = sum((l - avg_lum) ** 2 for l in all_lums) / max(len(all_lums), 1)
    contrast_std = variance ** 0.5
    avg_warmth = warm_sum / max(len(pixels), 1)

    if avg_border_lum < 95:
        mood = "dark_moody"
        suggested_style = "dark_glow"
        suggested_family = "dark_spotlight"
    elif avg_border_lum > 185 and contrast_std < 68:
        mood = "bright_minimal"
        suggested_style = "editorial_clean"
        suggested_family = "minimal_product_poster"
    elif contrast_std >= 72:
        mood = "high_contrast_bold"
        suggested_style = "editorial_clean"
        suggested_family = "stat_callout"
    else:
        mood = "warm_editorial" if avg_warmth >= 8 else "clean_editorial"
        suggested_style = "editorial_clean"
        suggested_family = "hero_editorial"

    return {
        "source": str(ref_path),
        "mood": mood,
        "suggested_style": suggested_style,
        "suggested_layout_family": suggested_family,
        "avg_border_luminance": round(avg_border_lum, 1),
        "contrast_std": round(contrast_std, 1),
        "accent_rgb": best_accent,
        "accent_saturation": round(max(0.0, best_sat), 3),
    }


def apply_reference_mood_to_palette(
    pal: Dict[str, Any],
    ref_style: Dict[str, Any],
    blend: float = 0.30,
) -> Dict[str, Any]:
    """Subtly harmonize a brand palette's accent with a reference image/Reel mood without erasing brand identity."""
    out = dict(pal)
    ref_rgb = ref_style.get("accent_rgb")
    if ref_rgb and ref_style.get("accent_saturation", 0.0) >= 0.28 and isinstance(pal.get("accent"), tuple):
        cur = pal["accent"]
        blended = tuple(int(round(cur[i] * (1.0 - blend) + ref_rgb[i] * blend)) for i in range(3))
        out["accent"] = blended + (cur[3],) if len(cur) == 4 else blended
    return out


def _build_badges(sku_info: Dict, flatlay_bg: Image.Image, accent, size: int = 144) -> List[Image.Image]:
    badges: List[Image.Image] = []
    for p in sku_info.get("badges", [])[:4]:
        if os.path.exists(p):
            badges.append(make_circular_badge_from_file(Image.open(p).convert("RGBA"), size, accent, 4))
    sw, sh = flatlay_bg.size
    while len(badges) < 4:
        rx0, ry0, rx1, ry1 = DEFAULT_CROP_BOXES[len(badges)]
        box = (int(rx0 * sw), int(ry0 * sh), max(1, int(rx1 * sw)), max(1, int(ry1 * sh)))
        badges.append(make_circular_crop(flatlay_bg, box, size, accent, 4))
    return badges


def _scale_y(y_ref: float, h: int, ref_h: float = 1350.0) -> int:
    return int(round(y_ref * (h / ref_h)))


def render_design_1(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    studio_bg: Image.Image,
    badges: List[Image.Image],
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 20))
    border_w = int(lt.get("border_width", 1 if style == "editorial_clean" else 2))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    cx = w // 2
    bg_col = pal["bg"]
    card_col = pal["card"]
    seal_col = pal["seal_bg"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    card_text = pal["text"]
    light_canvas = _is_light_bg(bg_col)
    canvas_title_col = seal_col if light_canvas else card_text
    canvas_sub_col = card_col if light_canvas else accent_light

    d1 = Image.new("RGBA", (w, h), bg_col)
    if style == "dark_glow" and not light_canvas:
        glow = Image.new("RGBA", (w, h), _transparent(pal))
        gd = ImageDraw.Draw(glow)
        max_r = min(w, h) // 2
        for r in range(max_r, 40, -10):
            a = int(68 * (1 - r / float(max_r)))
            gd.ellipse([cx - r, (h // 2) - r, cx + r, (h // 2) + r], fill=_tint_rgba(accent, a))
        d1 = Image.alpha_composite(d1, glow)

    ped_h = int(h * 0.30)
    sbw, sbh = studio_bg.size
    pedestal_crop = studio_bg.crop((0, int(sbh * 0.68), max(1, sbw), max(1, sbh))).resize((w, max(1, ped_h)), Image.LANCZOS)
    ped_mask = Image.new("L", (w, max(1, ped_h)), 0)
    pmd = ImageDraw.Draw(ped_mask)
    max_opacity = 165 if style == "editorial_clean" else 255
    for y in range(ped_h):
        pmd.line([(0, y), (w, y)], fill=int(min(max_opacity, (y / max(1.0, ped_h * 0.30)) * max_opacity)))
    d1.paste(pedestal_crop, (0, h - ped_h), ped_mask)

    draw1 = ImageDraw.Draw(d1)
    draw1.rounded_rectangle([26, 26, w - 26, h - 26], radius=radius, outline=accent, width=border_w)

    callouts = list(copy.get("callouts") or [])

    if h < 700:
        logo_sm = fit_aspect_box(logo, 96, 96)
        paste_centered_shadow(d1, logo_sm, 95, 95, (0, 4), 8, 110)
        b1 = fit_aspect_box(bottle, 220, int(h * 0.78))
        paste_centered_shadow(d1, b1, cx, int(h * 0.50), (0, 14), 18, 145)
        draw_centered_text(draw1, cx * 0.45, int(h * 0.36), copy.get("headline", ""), _sized_font(30, bold=True, serif=(style != "editorial_clean"), type_scale=tscale), canvas_title_col)
        draw_centered_text(draw1, cx * 0.45, int(h * 0.47), copy.get("subhead", ""), _sized_font(21, bold="semi", type_scale=tscale), canvas_sub_col)
        for i, c_item in enumerate(callouts[:2]):
            cy_c = int(h * (0.64 + i * 0.18))
            draw_centered_card(draw1, cx * 0.45, cy_c, 290, 72, radius=14, fill=card_col, outline=accent, width=border_w)
            draw_centered_text(draw1, cx * 0.45, cy_c - 14, c_item.get("title", ""), _sized_font(21, bold=True, type_scale=tscale), accent_light)
            draw_centered_text(draw1, cx * 0.45, cy_c + 16, c_item.get("benefit", ""), _sized_font(21, type_scale=tscale), card_text)
        for i, c_item in enumerate(callouts[2:4]):
            cy_c = int(h * (0.34 + i * 0.24))
            draw_centered_card(draw1, w - cx * 0.45, cy_c, 290, 72, radius=14, fill=card_col, outline=accent, width=border_w)
            draw_centered_text(draw1, w - cx * 0.45, cy_c - 14, c_item.get("title", ""), _sized_font(21, bold=True, type_scale=tscale), accent_light)
            draw_centered_text(draw1, w - cx * 0.45, cy_c + 16, c_item.get("benefit", ""), _sized_font(21, type_scale=tscale), card_text)
        draw_centered_card(draw1, w - cx * 0.45, h - 80, 320, 58, radius=16, fill=seal_col, outline=accent, width=border_w)
        draw_centered_text(draw1, w - cx * 0.45, h - 80, meta["domain"] or copy.get("cta", "SHOP NOW"), _sized_font(21, bold=True, type_scale=tscale), accent_light)
        return d1

    head_y = max(safe_top + 36, _scale_y(92, h))
    logo_sm = fit_aspect_box(logo, 124, 124)
    paste_centered_shadow(d1, logo_sm, 125, head_y + 18, (0, 6), 10, 110)
    headline = copy.get("headline", "")
    title_size = 46 if len(headline) <= 22 else 36
    draw_centered_text(draw1, cx + 45, head_y, headline, _sized_font(title_size, bold=True, serif=True, type_scale=tscale), canvas_title_col)
    draw_centered_text(draw1, cx + 45, head_y + 54, copy.get("subhead", ""), _sized_font(24, bold="semi", type_scale=tscale), canvas_sub_col)

    b1 = fit_aspect_box(bottle, int(w * 0.30), int(h * 0.68))
    paste_centered_shadow(d1, b1, cx, int(h * 0.52), (0, 20), 24, 155)

    left_cx = int(w * 0.176)
    right_cx = w - left_cx
    y_positions = [
        (left_cx, 1, _scale_y(390, h), _scale_y(475, h), _scale_y(530, h)),
        (left_cx, 1, _scale_y(750, h), _scale_y(750, h), _scale_y(890, h)),
        (right_cx, -1, _scale_y(390, h), _scale_y(475, h), _scale_y(530, h)),
        (right_cx, -1, _scale_y(750, h), _scale_y(750, h), _scale_y(890, h)),
    ]
    for idx, (col_cx, dir_sign, badge_cy, ptr_y, card_cy) in enumerate(y_positions):
        if idx >= len(callouts):
            break
        paste_centered(d1, badges[idx % len(badges)], col_cx, badge_cy)
        line_start_x = col_cx + dir_sign * 76
        line_end_x = cx - dir_sign * int(w * 0.12)
        draw1.line([(line_start_x, badge_cy), (line_end_x, ptr_y)], fill=accent, width=border_w + 1)
        draw1.ellipse([line_end_x - 6, ptr_y - 6, line_end_x + 6, ptr_y + 6], fill=accent)
        card_w = min(280, int(w * 0.26))
        draw_centered_card(draw1, col_cx, card_cy, card_w, 92, radius=16, fill=card_col, outline=accent, width=border_w)
        draw_centered_text(draw1, col_cx, card_cy - 16, callouts[idx].get("title", ""), _sized_font(22, bold=True, type_scale=tscale), accent_light)
        draw_centered_text(draw1, col_cx, card_cy + 18, callouts[idx].get("benefit", ""), _sized_font(21, type_scale=tscale), card_text)

    cta_txt = copy.get("cta", "SHOP TODAY")
    footer_txt = f"{cta_txt}   •   {meta['domain']}" if meta["domain"] else cta_txt
    foot_y = min(safe_bot - 42, h - _scale_y(92, h) if h >= 1080 else h - 65)
    draw_centered_card(draw1, cx, foot_y, int(w * 0.88), 78, radius=radius, fill=seal_col, outline=accent, width=border_w)
    draw_centered_text(draw1, cx, foot_y, footer_txt, _sized_font(24, bold=True, type_scale=tscale), accent_light)
    return d1


def render_design_2(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    flatlay_bg: Image.Image,
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 22))
    border_w = int(lt.get("border_width", 2))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    cx = w // 2
    bg_col = pal["bg"]
    card_col = pal["card"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    seal_col = pal["seal_bg"]
    white = pal["text"]
    text_muted = pal["text_muted"]
    danger = pal["danger"]
    danger_card = pal["danger_card"]
    header_fill = card_col if _is_light_bg(bg_col) else bg_col

    bg2 = flatlay_bg.resize((w, h), Image.LANCZOS).filter(ImageFilter.GaussianBlur(radius=8))
    overlay2 = Image.new("RGBA", (w, h), _tint_rgba(accent_light, 225))
    d2 = Image.alpha_composite(bg2, overlay2)
    draw2 = ImageDraw.Draw(d2)

    head_cy = max(safe_top + 60, _scale_y(132, h))
    head_h = min(192, max(96, int(h * 0.15)))
    draw_centered_card(draw2, cx, head_cy, int(w * 0.93), head_h, radius=radius, fill=header_fill, outline=accent, width=border_w)
    logo_d2 = fit_aspect_box(logo, int(head_h * 0.72), int(head_h * 0.72))
    paste_centered(d2, logo_d2, int(w * 0.12), head_cy)
    draw_centered_text(draw2, cx + int(w * 0.05), head_cy - int(head_h * 0.20), copy.get("mistake_kicker", "THE #1 MISTAKE"), _sized_font(int(head_h * 0.13), bold=True, type_scale=tscale), accent)
    draw_centered_text(draw2, cx + int(w * 0.05), head_cy + int(head_h * 0.12), copy.get("mistake_headline", copy.get("headline", "")), _sized_font(int(head_h * 0.24), bold=True, serif=True, type_scale=tscale), white)

    card_cy = int(h * 0.525)
    card_h = max(220, int(h * 0.56))
    col_w = int(w * 0.345)
    left_cx = int(w * 0.21)
    mid_cx = int(w * 0.585)
    bottle_cx = int(w * 0.88)
    pill_h = min(70, max(48, int(card_h * 0.11)))
    pill_cy = card_cy - card_h // 2 + int(pill_h * 0.95)

    draw_centered_card(draw2, left_cx, card_cy, col_w, card_h, radius=radius, fill=danger_card, outline=danger, width=border_w)
    draw_centered_card(draw2, left_cx, pill_cy, int(col_w * 0.88), pill_h, radius=14, fill=danger, outline=danger, width=1)
    draw_centered_text(draw2, left_cx, pill_cy, copy.get("mistake_left_title", "REGULAR"), _sized_font(int(pill_h * 0.32), bold=True, type_scale=tscale), white)

    bad_items = copy.get("mistake_left", [])[:4]
    step_y = max(48, (card_h - int(pill_h * 2.2)) // max(len(bad_items), 1))
    yy = pill_cy + int(pill_h * 1.35)
    left_icon_x = left_cx - int(col_w * 0.38)
    item_font_sz = max(MIN_FONT_PX, min(23, int(card_h * 0.032)))
    for item in bad_items:
        draw_cross_badge(draw2, left_icon_x, yy, r=14, bg=danger, fg=white)
        draw2.text((left_icon_x + 28, yy), item, font=_sized_font(item_font_sz, bold="semi", type_scale=tscale), fill=text_muted, anchor="lm")
        yy += step_y

    draw_centered_card(draw2, mid_cx, card_cy, col_w, card_h, radius=radius, fill=header_fill, outline=accent, width=border_w)
    draw_centered_card(draw2, mid_cx, pill_cy, int(col_w * 0.88), pill_h, radius=14, fill=card_col, outline=accent, width=1)
    draw_centered_text(draw2, mid_cx, pill_cy, copy.get("mistake_right_title", copy.get("headline", "")), _sized_font(int(pill_h * 0.32), bold=True, type_scale=tscale), accent_light)

    good_items = copy.get("mistake_right", [])[:4]
    yy = pill_cy + int(pill_h * 1.35)
    mid_icon_x = mid_cx - int(col_w * 0.38)
    for item in good_items:
        draw_check_badge(draw2, mid_icon_x, yy, r=14, bg=card_col, outline=accent, fg=white)
        draw2.text((mid_icon_x + 28, yy), item, font=_sized_font(item_font_sz, bold=True, type_scale=tscale), fill=white, anchor="lm")
        yy += step_y

    b2 = fit_aspect_box(bottle, int(w * 0.22), int(h * 0.58))
    paste_centered_shadow(d2, b2, bottle_cx, int(h * 0.53), (0, 16), 20, 150)

    foot_y = min(safe_bot - 45, h - _scale_y(95, h) if h >= 1080 else h - 52)
    foot_h = min(90, max(54, int(h * 0.075)))
    hl = copy.get("headline", "")
    footer_txt = f"{hl}   •   {meta['domain']}" if meta["domain"] else hl
    draw_centered_card(draw2, cx, foot_y, int(w * 0.93), foot_h, radius=radius, fill=seal_col, outline=accent, width=border_w)
    draw_centered_text(draw2, cx, foot_y, footer_txt, _sized_font(int(foot_h * 0.28), bold=True, type_scale=tscale), accent)
    return d2


def render_design_3(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    studio_bg: Image.Image,
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 20))
    border_w = int(lt.get("border_width", 1 if style == "editorial_clean" else 2))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    cx = w // 2
    bg_col = pal["bg"]
    card_col = pal["card"]
    seal_col = pal["seal_bg"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    white = pal["text"]
    panel_bg = seal_col if _is_light_bg(bg_col) else bg_col

    d3 = Image.new("RGBA", (w, h), panel_bg)
    sbw, sbh = studio_bg.size
    left_scene = studio_bg.crop((int(sbw * 0.22), 0, max(1, int(sbw * 0.89)), max(1, sbh))).resize((int(w * 0.58), h), Image.LANCZOS)
    d3.paste(left_scene, (0, 0))

    grad = Image.new("RGBA", (w, h), _transparent(pal))
    gd3 = ImageDraw.Draw(grad)
    x_start, x_end = int(w * 0.35), int(w * 0.52)
    for x in range(x_start, x_end):
        a = int(255 * ((x - x_start) / float(max(1, x_end - x_start))))
        gd3.line([(x, 0), (x, h)], fill=_tint_rgba(panel_bg, a))
    gd3.rectangle([x_end, 0, w, h], fill=panel_bg)
    d3 = Image.alpha_composite(d3, grad)

    draw3 = ImageDraw.Draw(d3)
    draw3.rounded_rectangle([24, 24, w - 24, h - 24], radius=radius, outline=accent, width=border_w)

    right_panel_cx = int(w * 0.70)
    top_base = max(safe_top + 42, _scale_y(82, h))
    logo_d3 = fit_aspect_box(logo, min(124, int(h * 0.14)), min(124, int(h * 0.14)))
    paste_centered(d3, logo_d3, int(w * 0.507), top_base + 42)
    draw_centered_text(draw3, int(w * 0.755), top_base, copy.get("ritual_kicker", "DAILY RITUAL"), _sized_font(_scale_y(21, h), bold=True, type_scale=tscale), accent)
    draw_centered_text(draw3, int(w * 0.755), top_base + 46, copy.get("ritual_title_1", copy.get("headline", "")), _sized_font(_scale_y(38, h), bold=True, serif=True, type_scale=tscale), white)
    draw_centered_text(draw3, int(w * 0.755), top_base + 94, copy.get("ritual_title_2", "in 3 Simple Steps"), _sized_font(_scale_y(34, h), bold=True, serif=True, type_scale=tscale), accent_light)

    steps = copy.get("ritual_steps", [])[:3]
    sy = max(top_base + 165, _scale_y(395, h))
    step_gap = max(115, _scale_y(265, h))
    card_h = min(210, max(92, int(step_gap * 0.79)))
    step_card_w = min(540, int(w * 0.48))
    for step in steps:
        draw_centered_card(draw3, right_panel_cx, sy, step_card_w, card_h, radius=radius, fill=card_col, outline=accent, width=border_w)
        draw_centered_text(draw3, right_panel_cx, sy - int(card_h * 0.18), step.get("title", ""), _sized_font(int(card_h * 0.15), bold=True, type_scale=tscale), accent)
        draw_centered_text(draw3, right_panel_cx, sy + int(card_h * 0.16), step.get("line", ""), _sized_font(int(card_h * 0.12), bold="semi", type_scale=tscale), white)
        sy += step_gap

    foot_y = min(safe_bot - 45, h - _scale_y(95, h) if h >= 1080 else h - 52)
    foot_h = min(88, max(54, int(h * 0.075)))
    cta_txt = copy.get("cta", "SHOP TODAY")
    footer_txt = f"{cta_txt}   •   {meta['domain']}" if meta["domain"] else cta_txt
    draw_centered_card(draw3, cx, foot_y, int(w * 0.92), foot_h, radius=radius, fill=seal_col, outline=accent, width=border_w)
    draw_centered_text(draw3, cx, foot_y, footer_txt, _sized_font(int(foot_h * 0.28), bold=True, type_scale=tscale), accent_light)
    return d3


def render_stat_callout(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    studio_bg: Image.Image,
    badges: List[Image.Image],
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    """Composition 4 (`stat_callout`): Oversized proof stat / review card on left + tall hero product on right."""
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 22))
    border_w = int(lt.get("border_width", 2))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    bg_col = pal["bg"]
    card_col = pal["card"]
    seal_col = pal["seal_bg"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    text_col = pal["text"]
    light_canvas = _is_light_bg(bg_col)
    title_col = seal_col if light_canvas else text_col

    canvas = Image.new("RGBA", (w, h), bg_col)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([24, 24, w - 24, h - 24], radius=radius, outline=accent, width=border_w)

    # Top-left logo + eyebrow
    top_y = max(safe_top + 48, _scale_y(96, h))
    logo_sm = fit_aspect_box(logo, 108, 108)
    paste_centered_shadow(canvas, logo_sm, int(w * 0.12), top_y, (0, 4), 8, 100)
    kicker = copy.get("stat_kicker", copy.get("subhead", "VERIFIED CUSTOMER PROOF"))
    draw.text((int(w * 0.22), top_y - 16), kicker[:38].upper(), font=_sized_font(22, bold=True, type_scale=tscale), fill=accent, anchor="lm")
    draw.text((int(w * 0.22), top_y + 20), copy.get("headline", "")[:34], font=_sized_font(32, bold=True, serif=True, type_scale=tscale), fill=title_col, anchor="lm")

    # Left column: Big Hero Stat Card + 2 proof bullets
    left_cx = int(w * 0.34)
    left_w = int(w * 0.54)
    stat_cy = int(h * 0.42)
    stat_h = max(210, int(h * 0.28))
    draw_centered_card(canvas_draw := draw, left_cx, stat_cy, left_w, stat_h, radius=radius, fill=card_col, outline=accent, width=border_w)
    stat_big = str(copy.get("stat_value") or copy.get("proof_stat") or "").strip()
    stat_label = str(copy.get("stat_label") or "").strip()
    if not stat_big or not stat_label:
        raise ValueError(
            "stat_callout layout requires real 'stat_value' and 'stat_label' in creative_copy.json "
            "(never fabricates fake '4.8 ★ Verified Customer Rating' social proof)."
        )
    draw_centered_text(canvas_draw, left_cx, stat_cy - int(stat_h * 0.18), stat_big[:18], _sized_font(min(84, int(stat_h * 0.34)), bold=True, serif=True, type_scale=tscale), accent)
    draw_centered_text(canvas_draw, left_cx, stat_cy + int(stat_h * 0.22), stat_label[:36], _sized_font(24, bold="semi", type_scale=tscale), text_col)

    callouts = list(copy.get("callouts") or [])
    for idx, item in enumerate(callouts[:2]):
        py = int(h * (0.64 + idx * 0.115))
        draw_centered_card(draw, left_cx, py, left_w, max(76, int(h * 0.088)), radius=16, fill=seal_col, outline=accent, width=border_w)
        line_txt = f"{item.get('title', '')} — {item.get('benefit', '')}".strip(" —")
        draw_centered_text(draw, left_cx, py, line_txt[:42], _sized_font(22, bold=True, type_scale=tscale), accent_light)

    # Right column: Tall hero bottle on soft accented plinth
    right_cx = int(w * 0.79)
    plinth_h = max(140, int(h * 0.56))
    draw_centered_card(draw, right_cx, int(h * 0.54), int(w * 0.28), plinth_h, radius=radius, fill=_tint_rgba(accent_light, 55), outline=accent, width=1)
    hero = fit_aspect_box(bottle, int(w * 0.30), int(h * 0.56))
    paste_centered_shadow(canvas, hero, right_cx, int(h * 0.52), (0, 18), 22, 145)

    foot_y = min(safe_bot - 42, h - _scale_y(88, h) if h >= 1080 else h - 54)
    cta_txt = copy.get("cta", "SHOP TODAY")
    footer_txt = f"{cta_txt}   •   {meta['domain']}" if meta["domain"] else cta_txt
    draw_centered_card(draw, w // 2, foot_y, int(w * 0.90), max(56, min(80, int(h * 0.072))), radius=radius, fill=seal_col, outline=accent, width=border_w)
    draw_centered_text(draw, w // 2, foot_y, footer_txt, _sized_font(24, bold=True, type_scale=tscale), accent_light)
    return canvas


def render_minimal_poster(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    studio_bg: Image.Image,
    badges: List[Image.Image],
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    """Composition 5 (`minimal_product_poster`): Editorial type specimen header + generous whitespace + centered plinth hero."""
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 18))
    border_w = int(lt.get("border_width", 1))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    bg_col = pal["bg"]
    card_col = pal["card"]
    seal_col = pal["seal_bg"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    text_col = pal["text"]
    light_canvas = _is_light_bg(bg_col)
    ink_col = seal_col if light_canvas else text_col
    sub_col = card_col if light_canvas else accent_light

    canvas = Image.new("RGBA", (w, h), bg_col)
    draw = ImageDraw.Draw(canvas)
    margin = int(w * 0.065)

    # Top editorial masthead rule + stacked display typography
    top_y = max(safe_top + 34, _scale_y(78, h))
    brand_tag = str(meta.get("brand_name") or "").strip().upper()
    if brand_tag and brand_tag != "YOUR BRAND":
        draw.text((margin, top_y), brand_tag[:28], font=_sized_font(22, bold=True, type_scale=tscale), fill=accent, anchor="lm")
    draw.line([(margin, top_y + 28), (w - margin, top_y + 28)], fill=accent, width=max(1, border_w))

    hl = copy.get("headline", "")
    hl_size = 54 if len(hl) <= 20 else 42
    draw.text((margin, top_y + 82), hl[:32], font=_sized_font(hl_size, bold=True, serif=True, type_scale=tscale), fill=ink_col, anchor="lm")
    draw.text((margin, top_y + 136), copy.get("subhead", "")[:52], font=_sized_font(24, bold="semi", type_scale=tscale), fill=sub_col, anchor="lm")

    # Clean architectural plinth frame + centered hero product
    frame_top = max(top_y + 178, int(h * 0.27))
    frame_bot = min(safe_bot - 110, int(h * 0.84))
    frame_cy = (frame_top + frame_bot) // 2
    frame_h = max(180, frame_bot - frame_top)
    draw_centered_card(draw, w // 2, frame_cy, w - margin * 2, frame_h, radius=radius, fill=card_col, outline=accent, width=max(1, border_w))

    hero = fit_aspect_box(bottle, int(w * 0.42), int(frame_h * 0.84))
    paste_centered_shadow(canvas, hero, w // 2, frame_cy, (0, 20), 26, 140)

    # Corner seal logo inside frame bottom-right
    logo_sm = fit_aspect_box(logo, 96, 96)
    paste_centered_shadow(canvas, logo_sm, w - margin - 72, frame_bot - 70, (0, 4), 8, 90)

    # Minimal bottom strip: 1 concise benefit left + pill CTA right
    foot_y = min(safe_bot - 42, h - _scale_y(78, h) if h >= 1080 else h - 48)
    first_callout = (copy.get("callouts") or [{}])[0]
    left_note = first_callout.get("title") or meta.get("domain") or ""
    draw.text((margin, foot_y), left_note[:30], font=_sized_font(23, bold="semi", type_scale=tscale), fill=ink_col, anchor="lm")
    pill_w = min(310, int(w * 0.34))
    pill_cx = w - margin - pill_w // 2
    draw_centered_card(draw, pill_cx, foot_y, pill_w, 60, radius=30, fill=seal_col, outline=accent, width=border_w)
    draw_centered_text(draw, pill_cx, foot_y, copy.get("cta", "EXPLORE NOW")[:18], _sized_font(22, bold=True, type_scale=tscale), accent_light)
    return canvas


def render_dark_spotlight(
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    studio_bg: Image.Image,
    badges: List[Image.Image],
    style: str = "dark_glow",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    """Composition 6 (`dark_spotlight`): High-contrast moody studio spotlight + oversized hero + 3-spec horizontal strip."""
    lt = layout_tokens or {}
    radius = int(lt.get("corner_radius", 20))
    border_w = int(lt.get("border_width", 2))
    tscale = float(lt.get("type_scale", 1.0))
    safe_top, safe_bot = safe_zone(aspect, w, h)

    cx = w // 2
    dark_bg = pal["seal_bg"]
    card_col = pal["card"]
    accent = pal["accent"]
    accent_light = pal["accent_light"]
    text_col = pal["text"]

    canvas = Image.new("RGBA", (w, h), dark_bg)
    glow = Image.new("RGBA", (w, h), _transparent(pal))
    gd = ImageDraw.Draw(glow)
    max_r = int(min(w, h) * 0.46)
    spot_cy = int(h * 0.46)
    for r in range(max_r, 30, -10):
        alpha = int(85 * (1.0 - r / float(max_r)))
        gd.ellipse([cx - r, spot_cy - r, cx + r, spot_cy + r], fill=_tint_rgba(accent, alpha))
    canvas = Image.alpha_composite(canvas, glow)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([22, 22, w - 22, h - 22], radius=radius, outline=accent, width=border_w)

    # Centered top logo + display headline
    top_y = max(safe_top + 40, _scale_y(88, h))
    logo_sm = fit_aspect_box(logo, 92, 92)
    paste_centered_shadow(canvas, logo_sm, cx, top_y, (0, 4), 10, 110)
    draw_centered_text(draw, cx, top_y + 76, copy.get("headline", "")[:34], _sized_font(44, bold=True, serif=True, type_scale=tscale), text_col)
    draw_centered_text(draw, cx, top_y + 124, copy.get("subhead", "")[:48], _sized_font(23, bold="semi", type_scale=tscale), accent_light)

    # Oversized hero bottle in radial spotlight
    hero = fit_aspect_box(bottle, int(w * 0.36), int(h * 0.46))
    paste_centered_shadow(canvas, hero, cx, int(h * 0.49), (0, 22), 28, 175)

    # 3-column horizontal spec strip across lower third
    callouts = list(copy.get("callouts") or [])
    strip_y = int(h * 0.775)
    col_count = max(1, min(3, len(callouts))) if callouts else 3
    gap = 18
    total_w = int(w * 0.90)
    tile_w = (total_w - gap * (col_count - 1)) // col_count
    tile_h = max(84, min(116, int(h * 0.095)))
    start_x = (w - total_w) // 2 + tile_w // 2
    for idx in range(col_count):
        item = callouts[idx] if idx < len(callouts) else {"title": f"Benefit {idx + 1}", "benefit": "Everyday Care"}
        tx = start_x + idx * (tile_w + gap)
        draw_centered_card(draw, tx, strip_y, tile_w, tile_h, radius=14, fill=card_col, outline=accent, width=border_w)
        draw_centered_text(draw, tx, strip_y - 16, str(item.get("title", ""))[:18], _sized_font(21, bold=True, type_scale=tscale), accent)
        draw_centered_text(draw, tx, strip_y + 18, str(item.get("benefit", ""))[:22], _sized_font(21, type_scale=tscale), text_col)

    foot_y = min(safe_bot - 42, h - _scale_y(86, h) if h >= 1080 else h - 50)
    cta_txt = copy.get("cta", "SHOP TODAY")
    footer_txt = f"{cta_txt}   •   {meta['domain']}" if meta["domain"] else cta_txt
    draw_centered_card(draw, cx, foot_y, int(w * 0.72), 68, radius=34, fill=accent, outline=accent_light, width=border_w)
    draw_centered_text(draw, cx, foot_y, footer_txt[:34], _sized_font(23, bold=True, type_scale=tscale), dark_bg)
    return canvas


def render_layout_family(
    family_id: str,
    *,
    w: int,
    h: int,
    pal: Dict[str, Any],
    meta: Dict[str, Any],
    copy: Dict[str, Any],
    logo: Image.Image,
    bottle: Image.Image,
    studio_bg: Image.Image,
    flatlay_bg: Image.Image,
    badges: List[Image.Image],
    style: str = "editorial_clean",
    aspect: str = "4:5",
    layout_tokens: Optional[Dict[str, Any]] = None,
) -> Image.Image:
    """Modular dispatcher mapping each of the 6 JSON layout families to its own distinct composition."""
    key = family_id.strip().lower()
    if key in ("hero_editorial", "design_1", "1"):
        return render_design_1(w, h, pal, meta, copy, logo, bottle, studio_bg, badges, style=style, aspect=aspect, layout_tokens=layout_tokens)
    if key in ("split_comparison", "design_2", "2"):
        return render_design_2(w, h, pal, meta, copy, logo, bottle, flatlay_bg, style=style, aspect=aspect, layout_tokens=layout_tokens)
    if key in ("ritual_steps", "design_3", "3"):
        return render_design_3(w, h, pal, meta, copy, logo, studio_bg, style=style, aspect=aspect, layout_tokens=layout_tokens)
    if key == "stat_callout":
        return render_stat_callout(w, h, pal, meta, copy, logo, bottle, studio_bg, badges, style=style, aspect=aspect, layout_tokens=layout_tokens)
    if key == "minimal_product_poster":
        return render_minimal_poster(w, h, pal, meta, copy, logo, bottle, studio_bg, badges, style=style, aspect=aspect, layout_tokens=layout_tokens)
    if key == "dark_spotlight":
        return render_dark_spotlight(w, h, pal, meta, copy, logo, bottle, studio_bg, badges, style=style, aspect=aspect, layout_tokens=layout_tokens)
    raise ValueError(
        f"Unsupported layout family '{family_id}'. Valid families: "
        "hero_editorial, split_comparison, ritual_steps, stat_callout, minimal_product_poster, dark_spotlight."
    )


LAYOUT_RENDERERS = {
    "hero_editorial": render_design_1,
    "split_comparison": render_design_2,
    "ritual_steps": render_design_3,
    "stat_callout": render_stat_callout,
    "minimal_product_poster": render_minimal_poster,
    "dark_spotlight": render_dark_spotlight,
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Render modular token-driven social designs (6 distinct layout families) for any SKU.")
    parser.add_argument("--sku", required=True, help="SKU handle from brand/products.json")
    parser.add_argument("--aspect", default="4:5", choices=list(IMAGE_ASPECTS.keys()), help="Target aspect ratio")
    parser.add_argument("--palette", default="", help="Palette key from brand_tokens.json (defaults to first)")
    parser.add_argument("--style", default="", choices=["", "editorial_clean", "dark_glow"])
    parser.add_argument(
        "--layout-family",
        default="",
        help="One or comma-separated layout families from layouts.json (e.g. 'stat_callout' or 'hero_editorial,minimal_product_poster,dark_spotlight'). User/AI chooses freely; zero forced lockout.",
    )
    parser.add_argument(
        "--reference-style",
        default="",
        help="Optional reference image (.png/.jpg/.webp) or trending Reel (.mp4/.mov) to extract mood, style, and accent harmony.",
    )
    parser.add_argument("--copy", required=True, help="Path to creative_copy.json")
    parser.add_argument("--designs", default="1,2,3", help="Legacy comma-separated design numbers (1,2,3) when --layout-family is omitted")
    parser.add_argument("--out", required=True, help="Output directory")
    args = parser.parse_args()

    tokens = load_tokens()
    layout_tokens = tokens.get("layout_tokens") or {}
    pal = load_palette(args.palette or None, tokens)
    meta = load_brand_meta(tokens)
    sku_info = load_sku(args.sku)
    copy = load_copy(args.copy)

    ref_style: Optional[Dict[str, Any]] = None
    if args.reference_style:
        ref_style = extract_reference_style(args.reference_style)
        pal = apply_reference_mood_to_palette(pal, ref_style)
        print(
            f"[REFERENCE STYLE] mood={ref_style['mood']} | style={ref_style['suggested_style']} | "
            f"suggested_family={ref_style['suggested_layout_family']} | lum={ref_style['avg_border_luminance']}"
        )

    requested_families = [x.strip() for x in (args.layout_family or "").split(",") if x.strip()]
    if not requested_families and ref_style:
        requested_families = [ref_style["suggested_layout_family"]]

    variety_info = suggest_layout_families(requested_families=requested_families)
    if variety_info.get("advisory_note"):
        print(f"[VARIETY] {variety_info['advisory_note']}")
    elif not requested_families:
        print(f"[VARIETY] Fresh layout suggestions (avoiding last {variety_info['window_posts']} posts): {', '.join(variety_info['fresh_suggestions'][:3])}")

    logo_path = meta.get("logo_main", "")
    if not logo_path or not os.path.exists(logo_path):
        raise FileNotFoundError(
            f"Brand logo missing at '{logo_path}'. Drop your brand logo into brand/assets/logo/logo_main.png before rendering."
        )

    cutout_p, studio_p, flatlay_p = resolve_hero_and_bgs(sku_info)
    bottle = Image.open(cutout_p).convert("RGBA")
    logo = Image.open(logo_path).convert("RGBA")
    studio_bg = Image.open(studio_p).convert("RGBA")
    flatlay_bg = Image.open(flatlay_p).convert("RGBA")
    badges = _build_badges(sku_info, flatlay_bg, pal["accent"])

    w, h = IMAGE_ASPECTS[args.aspect]
    suf = aspect_suffix(args.aspect, "4:5")
    os.makedirs(args.out, exist_ok=True)

    if requested_families:
        for fam_id in requested_families:
            fam_cfg = pick_layout_family(fam_id)
            eff_style = args.style or (ref_style["suggested_style"] if ref_style else "") or str(fam_cfg.get("style") or tokens.get("design_style") or "editorial_clean")
            img_out = render_layout_family(
                fam_cfg["renderer"],
                w=w,
                h=h,
                pal=pal,
                meta=meta,
                copy=copy,
                logo=logo,
                bottle=bottle,
                studio_bg=studio_bg,
                flatlay_bg=flatlay_bg,
                badges=badges,
                style=eff_style,
                aspect=args.aspect,
                layout_tokens=layout_tokens,
            )
            out_path = os.path.join(args.out, f"design_{fam_cfg['id']}{suf}.png")
            img_out.convert("RGB").save(out_path, "PNG")
            print("Saved:", out_path)
    else:
        style = args.style or str(tokens.get("design_style") or "editorial_clean")
        wanted = {x.strip() for x in args.designs.split(",") if x.strip()}
        if "1" in wanted:
            out1 = os.path.join(args.out, f"design_1_standard{suf}.png")
            render_design_1(w, h, pal, meta, copy, logo, bottle, studio_bg, badges, style=style, aspect=args.aspect, layout_tokens=layout_tokens).convert("RGB").save(out1, "PNG")
            print("Saved:", out1)
        if "2" in wanted:
            out2 = os.path.join(args.out, f"design_2_trend_mistake_hook{suf}.png")
            render_design_2(w, h, pal, meta, copy, logo, bottle, flatlay_bg, style=style, aspect=args.aspect, layout_tokens=layout_tokens).convert("RGB").save(out2, "PNG")
            print("Saved:", out2)
        if "3" in wanted:
            out3 = os.path.join(args.out, f"design_3_trend_ritual_hook{suf}.png")
            render_design_3(w, h, pal, meta, copy, logo, studio_bg, style=style, aspect=args.aspect, layout_tokens=layout_tokens).convert("RGB").save(out3, "PNG")
            print("Saved:", out3)


if __name__ == "__main__":
    main()
