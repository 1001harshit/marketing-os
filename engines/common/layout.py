"""Canvas dimensions, Instagram safe zones, and mathematically centered drawing helpers."""

from typing import Dict, Tuple
from PIL import Image, ImageDraw, ImageFilter


IMAGE_ASPECTS: Dict[str, Tuple[int, int]] = {
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "9:16": (1080, 1920),
    "1.91:1": (1200, 628),
}

VIDEO_ASPECTS: Dict[str, Tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}


def safe_zone(aspect: str, width: int, height: int) -> Tuple[int, int]:
    """Return (safe_top, safe_bot) pixel bounds; 9:16 uses Instagram Reels UI safe zone."""
    if aspect == "9:16":
        return 185, 1530
    return int(height * 0.06), int(height * 0.93)


def aspect_suffix(aspect: str, default_aspect: str) -> str:
    if aspect == default_aspect:
        return ""
    return "_" + aspect.replace(":", "x").replace(".", "_")


def fit_aspect_box(img: Image.Image, max_w: int, max_h: int) -> Image.Image:
    """Resize image preserving aspect ratio to fit within (max_w, max_h)."""
    iw, ih = img.size
    scale = min(max_w / float(iw), max_h / float(ih))
    nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
    return img.resize((nw, nh), Image.LANCZOS)


def draw_centered_text(draw: ImageDraw.ImageDraw, cx: float, cy: float, text: str, font, fill) -> None:
    draw.text((int(cx), int(cy)), text, font=font, fill=fill, anchor="mm")


def draw_centered_card(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    w: float,
    h: float,
    radius: int = 18,
    fill=(21, 59, 38, 242),
    outline=(212, 175, 55, 255),
    width: int = 2,
) -> Tuple[int, int, int, int]:
    x0, y0 = int(cx - w // 2), int(cy - h // 2)
    x1, y1 = int(cx + w // 2), int(cy + h // 2)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill, outline=outline, width=width)
    return x0, y0, x1, y1


def paste_centered(canvas: Image.Image, fg: Image.Image, cx: float, cy: float) -> None:
    canvas.alpha_composite(fg, (int(cx - fg.width // 2), int(cy - fg.height // 2)))


def paste_centered_shadow(
    canvas: Image.Image,
    fg: Image.Image,
    cx: float,
    cy: float,
    shadow_offset: Tuple[int, int] = (0, 14),
    blur: int = 18,
    alpha: int = 135,
) -> None:
    w, h = fg.size
    x = int(cx - w // 2)
    y = int(cy - h // 2)
    sh = Image.new("RGBA", (w + blur * 4, h + blur * 4), (0, 0, 0, 0))
    alpha_ch = fg.split()[3].point(lambda p: int(p * (alpha / 255.0)))
    black_fg = Image.new("RGBA", (w, h), (10, 8, 6, 255))
    sh.paste(black_fg, (blur * 2, blur * 2), alpha_ch)
    sh = sh.filter(ImageFilter.GaussianBlur(radius=blur))
    canvas.alpha_composite(sh, (x - blur * 2 + shadow_offset[0], y - blur * 2 + shadow_offset[1]))
    canvas.alpha_composite(fg, (x, y))


def make_circular_crop(
    src_img: Image.Image,
    box: Tuple[int, int, int, int],
    size: int,
    border_color,
    border_w: int = 4,
) -> Image.Image:
    sw, sh = src_img.size
    x0 = max(0, min(sw - 1, box[0]))
    y0 = max(0, min(sh - 1, box[1]))
    x1 = max(x0 + 1, min(sw, box[2]))
    y1 = max(y0 + 1, min(sh, box[3]))
    crop = src_img.crop((x0, y0, x1, y1)).resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size + border_w * 2, size + border_w * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    d.ellipse([0, 0, size + border_w * 2 - 1, size + border_w * 2 - 1], fill=border_color)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    out.paste(crop, (border_w, border_w), mask)
    return out


def make_circular_badge_from_file(badge_img: Image.Image, size: int, border_color, border_w: int = 4) -> Image.Image:
    bw, bh = badge_img.size
    side = min(bw, bh)
    cx, cy = bw // 2, bh // 2
    box = (cx - side // 2, cy - side // 2, cx + side // 2, cy + side // 2)
    return make_circular_crop(badge_img, box, size, border_color, border_w)


def draw_check_badge(draw: ImageDraw.ImageDraw, x: int, y: int, r: int = 18, bg=(46, 139, 87, 255), outline=(212, 175, 55, 255), fg=(255, 255, 255, 255)) -> None:
    draw.ellipse([x - r, y - r, x + r, y + r], fill=bg, outline=outline, width=2)
    draw.line([(x - 7, y), (x - 1, y + 6), (x + 8, y - 6)], fill=fg, width=3)


def draw_cross_badge(draw: ImageDraw.ImageDraw, x: int, y: int, r: int = 18, bg=(185, 50, 45, 255), fg=(255, 255, 255, 255)) -> None:
    draw.ellipse([x - r, y - r, x + r, y + r], fill=bg)
    draw.line([(x - 6, y - 6), (x + 6, y + 6)], fill=fg, width=3)
    draw.line([(x - 6, y + 6), (x + 6, y - 6)], fill=fg, width=3)
