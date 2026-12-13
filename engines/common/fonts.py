"""Font loader reading TrueType/OpenType fonts from brand/assets/fonts/ and brand/brand_tokens.json, with bundled OFL fallbacks."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional
from PIL import ImageFont

WORKSPACE_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FONT_DIR = os.path.join(WORKSPACE_ROOT, "brand", "assets", "fonts")
BUNDLED_OFL_FONT_DIR = os.path.join(WORKSPACE_ROOT, "engines", "video", "effects", "fonts")
TOKENS_PATH = os.path.join(WORKSPACE_ROOT, "brand", "brand_tokens.json")

SYSTEM_FONT_FALLBACKS = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
]

GENERIC_CSS_FAMILIES = {"serif", "sans-serif", "sans", "monospace", "cursive", "system-ui", "helvetica", "georgia"}


def _load_typography_tokens() -> Dict[str, Any]:
    if not os.path.exists(TOKENS_PATH):
        return {}
    try:
        with open(TOKENS_PATH, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("typography") or {}
    except Exception:
        return {}


def _parse_family_names(css_stack: str) -> List[str]:
    names: List[str] = []
    for raw in (css_stack or "").split(","):
        cleaned = raw.strip().strip("'").strip('"')
        if cleaned and cleaned.lower() not in GENERIC_CSS_FAMILIES:
            names.append(cleaned)
    return names


def _candidate_filenames_for_family(family: str, weight_suffixes: List[str]) -> List[str]:
    compact = re.sub(r"\s+", "", family)
    hyphen = re.sub(r"\s+", "-", family)
    cands: List[str] = []
    for base in (compact, hyphen):
        for suf in weight_suffixes:
            cands.append(f"{base}-{suf}.ttf")
            cands.append(f"{base}-{suf}.otf")
        cands.append(f"{base}.ttf")
        cands.append(f"{base}.otf")
    return cands


def _search_dir(directory: str, candidates: List[str]) -> Optional[str]:
    if not os.path.isdir(directory):
        return None
    existing = {fn.lower(): os.path.join(directory, fn) for fn in os.listdir(directory)}
    for c in candidates:
        hit = existing.get(c.lower())
        if hit and os.path.exists(hit):
            return hit
    return None


def _find_font_path(bold: Any = False, serif: bool = False) -> Optional[str]:
    typo = _load_typography_tokens()
    role = "serif_display" if serif else ("heading" if bold else "body")
    role_files = typo.get("role_files") or {}

    # 0. Explicit role -> file mapping in brand_tokens.json (#15)
    explicit_file = str(role_files.get(role) or "").strip()
    if explicit_file:
        cand = explicit_file if os.path.isabs(explicit_file) else os.path.join(FONT_DIR, explicit_file)
        if os.path.exists(cand):
            return cand
        print(f"[FONT WARNING] Mapped font for role '{role}' not found at '{cand}'; falling back.")

    if serif:
        stack = str(typo.get("packaging_serif_font") or "Playfair Display, Cormorant Garamond")
        weight_suffixes = ["Bold", "SemiBold", "Regular"] if bold else ["Regular", "Medium", "Bold"]
        bundled_defaults = ["PlayfairDisplay.ttf", "InstrumentSerif-Italic.ttf"]
    else:
        stack_key = "heading_font" if bold else "body_font"
        stack = str(typo.get(stack_key) or typo.get("heading_font") or "Montserrat, Poppins, Inter")
        if bold == "semi":
            weight_suffixes = ["SemiBold", "Medium", "Bold", "Regular"]
        elif bold:
            weight_suffixes = ["Bold", "ExtraBold", "SemiBold", "Regular"]
        else:
            weight_suffixes = ["Regular", "Medium", "SemiBold"]
        bundled_defaults = ["Montserrat.ttf", "Inter.ttf", "Anton-Regular.ttf"] if bold else ["Inter.ttf", "Montserrat.ttf"]

    families = _parse_family_names(stack)
    family_candidates: List[str] = []
    for fam in families:
        family_candidates.extend(_candidate_filenames_for_family(fam, weight_suffixes))

    # 1. Explicit brand/assets/fonts/ matching brand_tokens.json families
    hit = _search_dir(FONT_DIR, family_candidates)
    if hit:
        return hit

    # 2. Bundled OFL fonts matching brand_tokens.json families
    hit = _search_dir(BUNDLED_OFL_FONT_DIR, family_candidates)
    if hit:
        return hit

    # 3. Fallback to bundled role defaults (warn that brand font family wasn't matched)
    hit = _search_dir(BUNDLED_OFL_FONT_DIR, bundled_defaults)
    if hit:
        print(f"[FONT WARNING] No exact font file matched role '{role}' ({stack}); using bundled fallback '{os.path.basename(hit)}'.")
        return hit

    # 4. Linux container system font fallbacks
    for sys_font in SYSTEM_FONT_FALLBACKS:
        if os.path.exists(sys_font):
            print(f"[FONT WARNING] Using system fallback font '{sys_font}' for role '{role}'.")
            return sys_font
    return None


def _apply_variable_weight_if_supported(font: ImageFont.FreeTypeFont, bold: Any) -> None:
    target_wght = 700 if bold is True else (600 if bold == "semi" else 450)
    try:
        axes = font.get_variation_axes()
        if not axes:
            return
        vals = []
        for ax in axes:
            name = (ax.get("name") or b"").decode("utf-8", errors="ignore").lower() if isinstance(ax.get("name"), bytes) else str(ax.get("name") or "").lower()
            lo, hi, default = ax.get("minimum", 400), ax.get("maximum", 700), ax.get("default", 400)
            if "weight" in name or name == "wght":
                vals.append(max(lo, min(hi, target_wght)))
            else:
                vals.append(default)
        font.set_variation_by_axes(vals)
    except Exception:
        pass


def get_font(size: int, bold: Any = False, serif: bool = False) -> ImageFont.FreeTypeFont:
    """Return a PIL FreeTypeFont honoring brand/brand_tokens.json, brand/assets/fonts/, and bundled OFL fonts."""
    p = _find_font_path(bold=bold, serif=serif)
    if p:
        ft = ImageFont.truetype(p, max(8, int(size)))
        _apply_variable_weight_if_supported(ft, bold)
        return ft
    return ImageFont.load_default()
