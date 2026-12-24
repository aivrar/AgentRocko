"""Broadcast-quality RGBA motion-graphic card generator for VME.

Pure Pillow 2x-supersampled renderer (zero extra dependencies) that produces
crisp 1080p transparent or editorial RGBA PNG plates for:
- ``lower_third``: frosted rounded bar + cobalt/orange accent strip + title/subtitle
- ``hero_card``: dark editorial title/outro plate with optional Media CAS mascot/logo
- ``spotlight_frame``: dimmed screen mask with glowing rounded cutout + callout pill
- ``flow_card``: visual multi-step architecture/workflow explainer card
"""

from __future__ import annotations

import io
import math
import os
import re
import textwrap
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from PIL import ImageDraw

GRAPHIC_TEMPLATES = (
    "lower_third",
    "hero_card",
    "spotlight_frame",
    "flow_card",
)

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_POSITIONS = frozenset({
    "bottom_left",
    "bottom_center",
    "bottom_right",
    "top_left",
    "top_center",
    "top_right",
})

_FONT_CANDIDATES: dict[tuple[bool, bool], tuple[str, ...]] = {
    (True, False): (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ),
    (False, False): (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ),
    (True, True): (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "C:/Windows/Fonts/consolab.ttf",
    ),
    (False, True): (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "C:/Windows/Fonts/consola.ttf",
    ),
}


def _hex_to_rgba(value: Any, default: str, alpha: int = 255) -> tuple[int, int, int, int]:
    text = str(value or default).strip()
    if _HEX_COLOR.fullmatch(text) is None:
        raise ValueError(f"color must be a six-digit hex value, got {text!r}")
    r = int(text[1:3], 16)
    g = int(text[3:5], 16)
    b = int(text[5:7], 16)
    return (r, g, b, max(0, min(255, int(alpha))))


def _pil():
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "Pillow (PIL) is required to render VME motion-graphic plates"
        ) from exc
    return Image, ImageDraw, ImageFilter, ImageFont


def _load_font(size: int, *, bold: bool = False, mono: bool = False) -> Any:
    _, _, _, ImageFont = _pil()
    clamped = max(10, min(400, int(size)))
    for candidate in _FONT_CANDIDATES[(bold, mono)]:
        if os.path.exists(candidate):
            try:
                return ImageFont.truetype(candidate, clamped)
            except OSError:
                continue
    return ImageFont.load_default()


def _bounded_int(value: Any, name: str, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _bounded_float(value: Any, name: str, default: float, low: float, high: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if result < low or result > high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return result


def _clean_text(value: Any, name: str, *, required: bool = False, maximum: int = 400) -> str:
    if value is None:
        if required:
            raise ValueError(f"{name} is required")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    text = value.strip()
    if required and not text:
        raise ValueError(f"{name} must be non-empty")
    if len(text) > maximum:
        raise ValueError(f"{name} exceeds {maximum} characters")
    return text


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, max_lines: int = 4) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    for paragraph in text.splitlines():
        words = paragraph.split()
        if not words:
            continue
        current = words[0]
        for word in words[1:]:
            trial = f"{current} {word}"
            bbox = draw.textbbox((0, 0), trial, font=font)
            if (bbox[2] - bbox[0]) <= max_width:
                current = trial
            else:
                lines.append(current)
                current = word
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = textwrap.shorten(lines[-1], width=max(8, len(lines[-1]) - 3), placeholder="...")
    return lines


def _draw_blueprint_grid(img: Any, *, spacing: int, color: tuple[int, int, int, int]) -> None:
    Image, ImageDraw, _, _ = _pil()
    grid = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(grid, "RGBA")
    w, h = img.size
    for x in range(0, w, spacing):
        draw.line([(x, 0), (x, h)], fill=color, width=2)
    for y in range(0, h, spacing):
        draw.line([(0, y), (w, y)], fill=color, width=2)
    img.alpha_composite(grid)


def _load_cas_image(artifact_id: str, artifacts: Any) -> Any:
    Image, _, _, _ = _pil()
    if artifacts is None:
        raise ValueError("image_artifact_id requires an artifact store")
    if not isinstance(artifact_id, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact_id):
        raise ValueError("image_artifact_id must be a valid sha256 artifact id")
    _manifest, path = artifacts.resolve_verified_path(artifact_id)
    raw = Path(path).read_bytes()
    with Image.open(io.BytesIO(raw)) as loaded:
        return loaded.convert("RGBA")


def _render_lower_third(spec: Mapping[str, Any], width: int, height: int) -> Any:
    Image, ImageDraw, ImageFilter, _ = _pil()
    scale = 2
    sw, sh = width * scale, height * scale
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas, "RGBA")

    title = _clean_text(spec.get("title"), "title", required=True, maximum=160)
    subtitle = _clean_text(spec.get("subtitle"), "subtitle", maximum=240)
    kicker = _clean_text(spec.get("kicker"), "kicker", maximum=64).upper()
    position = str(spec.get("position", "bottom_left") or "bottom_left").lower()
    if position not in _POSITIONS:
        raise ValueError(f"position must be one of {sorted(_POSITIONS)}")

    accent = _hex_to_rgba(spec.get("accent_color"), "#3159ff", 255)
    bg = _hex_to_rgba(spec.get("background_color"), "#0b0d0f", int(round(_bounded_float(spec.get("background_opacity"), "background_opacity", 0.88, 0.2, 1.0) * 255)))
    text_color = _hex_to_rgba(spec.get("text_color"), "#f5f6f8", 255)
    sub_color = _hex_to_rgba(spec.get("subtitle_color"), "#c3cad6", 255)

    f_kicker = _load_font(int(sh * 0.018), bold=True, mono=True)
    f_title = _load_font(int(sh * 0.036), bold=True)
    f_sub = _load_font(int(sh * 0.024), bold=False)

    max_text_w = int(sw * 0.62)
    title_lines = _wrap_text(draw, title, f_title, max_text_w, max_lines=2)
    sub_lines = _wrap_text(draw, subtitle, f_sub, max_text_w, max_lines=2) if subtitle else []

    pad_x = int(sw * 0.022)
    pad_y = int(sh * 0.020)
    bar_w = int(sw * 0.0055)
    gap_bar = int(sw * 0.016)
    line_gap = int(sh * 0.009)

    widths: list[int] = []
    block_h = 0
    if kicker:
        kb = draw.textbbox((0, 0), kicker, font=f_kicker)
        widths.append(kb[2] - kb[0])
        block_h += (kb[3] - kb[1]) + line_gap
    for ln in title_lines:
        tb = draw.textbbox((0, 0), ln, font=f_title)
        widths.append(tb[2] - tb[0])
        block_h += (tb[3] - tb[1]) + line_gap
    for ln in sub_lines:
        sb = draw.textbbox((0, 0), ln, font=f_sub)
        widths.append(sb[2] - sb[0])
        block_h += (sb[3] - sb[1]) + line_gap
    block_h = max(block_h - line_gap, int(sh * 0.04))

    card_w = min(int(sw * 0.86), max(widths, default=200) + pad_x * 2 + bar_w + gap_bar)
    card_h = block_h + pad_y * 2

    margin_x = int(sw * 0.045)
    margin_y = int(sh * 0.055)
    if position.endswith("_left"):
        x0 = margin_x
    elif position.endswith("_right"):
        x0 = sw - margin_x - card_w
    else:
        x0 = (sw - card_w) // 2
    y0 = margin_y if position.startswith("top_") else sh - margin_y - card_h

    # Soft drop shadow
    shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow, "RGBA")
    radius = int(sh * 0.016)
    sdraw.rounded_rectangle(
        [x0, y0 + 10, x0 + card_w, y0 + card_h + 10],
        radius=radius,
        fill=(0, 0, 0, 145),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=14))
    canvas.alpha_composite(shadow)

    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle(
        [x0, y0, x0 + card_w, y0 + card_h],
        radius=radius,
        fill=bg,
        outline=(255, 255, 255, 38),
        width=2,
    )
    # Left accent bar
    bx0 = x0 + pad_x
    by0 = y0 + pad_y
    by1 = y0 + card_h - pad_y
    draw.rounded_rectangle([bx0, by0, bx0 + bar_w, by1], radius=bar_w // 2, fill=accent)

    tx = bx0 + bar_w + gap_bar
    ty = by0 - 2
    if kicker:
        draw.text((tx, ty), kicker, font=f_kicker, fill=(*accent[:3], 255))
        kb = draw.textbbox((0, 0), kicker, font=f_kicker)
        ty += (kb[3] - kb[1]) + line_gap
    for ln in title_lines:
        draw.text((tx, ty), ln, font=f_title, fill=text_color)
        tb = draw.textbbox((0, 0), ln, font=f_title)
        ty += (tb[3] - tb[1]) + line_gap
    for ln in sub_lines:
        draw.text((tx, ty), ln, font=f_sub, fill=sub_color)
        sb = draw.textbbox((0, 0), ln, font=f_sub)
        ty += (sb[3] - sb[1]) + line_gap

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def _render_hero_card(spec: Mapping[str, Any], width: int, height: int, *, artifacts: Any) -> Any:
    Image, ImageDraw, ImageFilter, _ = _pil()
    scale = 2
    sw, sh = width * scale, height * scale
    bg = _hex_to_rgba(spec.get("background_color"), "#0b0d0f", 255)
    accent = _hex_to_rgba(spec.get("accent_color"), "#3159ff", 255)
    secondary = _hex_to_rgba(spec.get("secondary_color"), "#ff8558", 255)
    text_color = _hex_to_rgba(spec.get("text_color"), "#f5f6f8", 255)
    sub_color = _hex_to_rgba(spec.get("subtitle_color"), "#b8c0ce", 255)

    canvas = Image.new("RGBA", (sw, sh), bg)
    _draw_blueprint_grid(canvas, spacing=int(sw * 0.045), color=(accent[0], accent[1], accent[2], 24))

    # Subtle ambient corner radial glow
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")
    gdraw.ellipse([int(sw * 0.52), int(-sh * 0.15), int(sw * 1.15), int(sh * 0.95)], fill=(accent[0], accent[1], accent[2], 54))
    gdraw.ellipse([int(-sw * 0.12), int(sh * 0.55), int(sw * 0.40), int(sh * 1.25)], fill=(secondary[0], secondary[1], secondary[2], 32))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(sh * 0.12)))
    canvas.alpha_composite(glow)

    draw = ImageDraw.Draw(canvas, "RGBA")
    title = _clean_text(spec.get("title"), "title", required=True, maximum=140)
    subtitle = _clean_text(spec.get("subtitle"), "subtitle", maximum=260)
    badge = _clean_text(spec.get("badge_text"), "badge_text", maximum=80).upper()
    cta = _clean_text(spec.get("cta"), "cta", maximum=120)
    image_artifact_id = spec.get("image_artifact_id")

    has_image = isinstance(image_artifact_id, str) and bool(image_artifact_id.strip())
    left_x = int(sw * 0.075)
    text_max_w = int(sw * (0.48 if has_image else 0.80))

    f_badge = _load_font(int(sh * 0.022), bold=True, mono=True)
    f_title = _load_font(int(sh * (0.078 if has_image else 0.088)), bold=True)
    f_sub = _load_font(int(sh * 0.032), bold=False)
    f_cta = _load_font(int(sh * 0.024), bold=True, mono=True)

    title_lines = _wrap_text(draw, title, f_title, text_max_w, max_lines=3)
    sub_lines = _wrap_text(draw, subtitle, f_sub, text_max_w, max_lines=3) if subtitle else []

    # Measure total vertical stack so it centers cleanly
    gap_sm = int(sh * 0.020)
    gap_md = int(sh * 0.032)
    total_h = 0
    if badge:
        total_h += int(sh * 0.048) + gap_md
    for ln in title_lines:
        b = draw.textbbox((0, 0), ln, font=f_title)
        total_h += (b[3] - b[1]) + gap_sm
    if sub_lines:
        total_h += gap_sm
        for ln in sub_lines:
            b = draw.textbbox((0, 0), ln, font=f_sub)
            total_h += (b[3] - b[1]) + int(sh * 0.014)
    if cta:
        total_h += gap_md + int(sh * 0.068)

    y = max(int(sh * 0.12), (sh - total_h) // 2)

    if badge:
        bb = draw.textbbox((0, 0), badge, font=f_badge)
        bw = (bb[2] - bb[0]) + int(sw * 0.036)
        bh = int(sh * 0.048)
        badge_fill = (
            min(255, bg[0] + int(accent[0] * 0.16)),
            min(255, bg[1] + int(accent[1] * 0.16)),
            min(255, bg[2] + int(accent[2] * 0.16)),
            255,
        )
        draw.rounded_rectangle([left_x, y, left_x + bw, y + bh], radius=bh // 2, fill=badge_fill, outline=(*accent[:3], 220), width=3)
        draw.text((left_x + int(sw * 0.018), y + (bh - (bb[3] - bb[1])) // 2 - 4), badge, font=f_badge, fill=(232, 238, 255, 255))
        y += bh + gap_md

    for ln in title_lines:
        draw.text((left_x, y), ln, font=f_title, fill=text_color)
        b = draw.textbbox((0, 0), ln, font=f_title)
        y += (b[3] - b[1]) + gap_sm

    # Crisp cobalt rule beneath headline with clean breathing room
    y += int(sh * 0.012)
    rule_w = int(sw * 0.10)
    draw.rectangle([left_x, y, left_x + rule_w, y + 6], fill=accent)
    y += gap_md + 6

    for ln in sub_lines:
        draw.text((left_x, y), ln, font=f_sub, fill=sub_color)
        b = draw.textbbox((0, 0), ln, font=f_sub)
        y += (b[3] - b[1]) + int(sh * 0.014)

    if cta:
        y += gap_md
        cb = draw.textbbox((0, 0), cta, font=f_cta)
        cw = (cb[2] - cb[0]) + int(sw * 0.044)
        ch = int(sh * 0.066)
        draw.rounded_rectangle([left_x, y, left_x + cw, y + ch], radius=12, fill=accent)
        draw.text((left_x + int(sw * 0.022), y + (ch - (cb[3] - cb[1])) // 2 - 4), cta, font=f_cta, fill=(255, 255, 255, 255))

    if has_image:
        art = _load_cas_image(image_artifact_id.strip(), artifacts)
        max_art_w = int(sw * 0.36)
        max_art_h = int(sh * 0.74)
        art.thumbnail((max_art_w, max_art_h), Image.Resampling.LANCZOS)
        ax = int(sw * 0.57) + (max_art_w - art.width) // 2
        ay = (sh - art.height) // 2
        # Soft backlight halo behind mascot/image
        halo = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        hdraw = ImageDraw.Draw(halo, "RGBA")
        hdraw.ellipse([ax - 30, ay - 30, ax + art.width + 30, ay + art.height + 30], fill=(accent[0], accent[1], accent[2], 70))
        halo = halo.filter(ImageFilter.GaussianBlur(radius=48))
        canvas.alpha_composite(halo)
        canvas.alpha_composite(art, (ax, ay))

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def _render_spotlight_frame(spec: Mapping[str, Any], width: int, height: int) -> Any:
    Image, ImageDraw, ImageFilter, _ = _pil()
    scale = 2
    sw, sh = width * scale, height * scale
    rect = spec.get("rect")
    if not isinstance(rect, Mapping):
        raise ValueError("spotlight_frame requires rect={x, y, w, h}")
    rx = _bounded_float(rect.get("x"), "rect.x", 0.1, 0.0, 0.95)
    ry = _bounded_float(rect.get("y"), "rect.y", 0.1, 0.0, 0.95)
    rw = _bounded_float(rect.get("w"), "rect.w", 0.4, 0.05, 1.0)
    rh = _bounded_float(rect.get("h"), "rect.h", 0.4, 0.05, 1.0)
    dim_opacity = _bounded_float(spec.get("dim_opacity"), "dim_opacity", 0.62, 0.0, 0.92)
    accent = _hex_to_rgba(spec.get("accent_color"), "#3159ff", 255)

    x0 = int(round(rx * sw))
    y0 = int(round(ry * sh))
    x1 = min(sw - 4, int(round((rx + rw) * sw)))
    y1 = min(sh - 4, int(round((ry + rh) * sh)))
    if x1 <= x0 + 16 or y1 <= y0 + 16:
        raise ValueError("spotlight_frame rect is too small")

    radius = int(sh * 0.018)
    # Build dark scrim with rounded transparent cutout
    mask = Image.new("L", (sw, sh), int(round(dim_opacity * 255)))
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=0)
    canvas = Image.new("RGBA", (sw, sh), (6, 8, 12, 0))
    canvas.putalpha(mask)

    # Outer glow around spotlight border
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")
    gdraw.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=(*accent[:3], 180), width=14)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=14))
    canvas.alpha_composite(glow)

    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, outline=accent, width=6)

    title = _clean_text(spec.get("title"), "title", maximum=100)
    subtitle = _clean_text(spec.get("subtitle"), "subtitle", maximum=180)
    if title:
        f_title = _load_font(int(sh * 0.028), bold=True)
        f_sub = _load_font(int(sh * 0.020), bold=False)
        tb = draw.textbbox((0, 0), title, font=f_title)
        sb = draw.textbbox((0, 0), subtitle, font=f_sub) if subtitle else (0, 0, 0, 0)
        pad_x, pad_y = int(sw * 0.020), int(sh * 0.016)
        sub_gap = 18
        pill_w = max(tb[2] - tb[0], sb[2] - sb[0]) + pad_x * 2 + 16
        pill_h = (tb[3] - tb[1]) + ((sb[3] - sb[1]) + sub_gap if subtitle else 0) + pad_y * 2
        gap = int(sh * 0.018)
        # Prefer above rect, else below, else inside top-left
        px = max(int(sw * 0.03), min(sw - pill_w - int(sw * 0.03), x0))
        if y0 - gap - pill_h >= int(sh * 0.03):
            py = y0 - gap - pill_h
        elif y1 + gap + pill_h <= sh - int(sh * 0.03):
            py = y1 + gap
        else:
            py = max(int(sh * 0.03), y0 + gap)
        draw.rounded_rectangle([px, py, px + pill_w, py + pill_h], radius=18, fill=(11, 13, 18, 240), outline=accent, width=4)
        draw.text((px + pad_x + 4, py + pad_y - 2), title, font=f_title, fill=(248, 250, 252, 255))
        if subtitle:
            draw.text((px + pad_x + 4, py + pad_y + (tb[3] - tb[1]) + sub_gap - 2), subtitle, font=f_sub, fill=(204, 212, 226, 255))

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def _render_flow_card(spec: Mapping[str, Any], width: int, height: int) -> Any:
    Image, ImageDraw, _, _ = _pil()
    scale = 2
    sw, sh = width * scale, height * scale
    bg_alpha = int(round(_bounded_float(spec.get("background_opacity"), "background_opacity", 0.94, 0.25, 1.0) * 255))
    bg = _hex_to_rgba(spec.get("background_color"), "#0b0d0f", bg_alpha)
    accent = _hex_to_rgba(spec.get("accent_color"), "#3159ff", 255)
    secondary = _hex_to_rgba(spec.get("secondary_color"), "#ff8558", 255)

    canvas = Image.new("RGBA", (sw, sh), bg)
    _draw_blueprint_grid(canvas, spacing=int(sw * 0.045), color=(accent[0], accent[1], accent[2], 24))
    draw = ImageDraw.Draw(canvas, "RGBA")

    title = _clean_text(spec.get("title"), "title", required=True, maximum=120)
    subtitle = _clean_text(spec.get("subtitle"), "subtitle", maximum=200)
    raw_steps = spec.get("steps")
    if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, (str, bytes)) or not (2 <= len(raw_steps) <= 5):
        raise ValueError("flow_card requires steps with 2 to 5 objects")

    steps: list[tuple[str, str, str]] = []
    for idx, item in enumerate(raw_steps, 1):
        if not isinstance(item, Mapping):
            raise ValueError(f"steps[{idx - 1}] must be an object")
        tag = _clean_text(item.get("tag") or f"0{idx}", f"steps[{idx - 1}].tag", maximum=24).upper()
        stitle = _clean_text(item.get("title"), f"steps[{idx - 1}].title", required=True, maximum=60)
        sdesc = _clean_text(item.get("description"), f"steps[{idx - 1}].description", maximum=140)
        steps.append((tag, stitle, sdesc))

    margin_x = int(sw * 0.065)
    top_y = int(sh * 0.12)
    f_head = _load_font(int(sh * 0.062), bold=True)
    f_sub = _load_font(int(sh * 0.028), bold=False)
    f_tag = _load_font(int(sh * 0.021), bold=True, mono=True)
    f_card_t = _load_font(int(sh * 0.035), bold=True)
    f_card_d = _load_font(int(sh * 0.025), bold=False)

    draw.text((margin_x, top_y), title, font=f_head, fill=(245, 246, 248, 255))
    hb = draw.textbbox((0, 0), title, font=f_head)
    cur_y = top_y + (hb[3] - hb[1]) + int(sh * 0.024)
    if subtitle:
        draw.text((margin_x, cur_y), subtitle, font=f_sub, fill=(180, 190, 208, 255))
        sb = draw.textbbox((0, 0), subtitle, font=f_sub)
        cur_y += (sb[3] - sb[1]) + int(sh * 0.048)
    else:
        cur_y += int(sh * 0.048)

    n = len(steps)
    gap = int(sw * 0.032)
    avail_w = sw - margin_x * 2
    card_w = (avail_w - gap * (n - 1)) // n
    card_h = int(sh * 0.34)
    card_y = max(cur_y, int(sh * 0.39))

    for i, (tag, stitle, sdesc) in enumerate(steps):
        cx = margin_x + i * (card_w + gap)
        is_last = i == n - 1
        border = secondary if is_last else accent
        draw.rounded_rectangle(
            [cx, card_y, cx + card_w, card_y + card_h],
            radius=24,
            fill=(18, 23, 33, 242),
            outline=(*border[:3], 210),
            width=4,
        )
        # Top accent strip inside card
        draw.rectangle([cx + 28, card_y + 28, cx + 116, card_y + 36], fill=border)
        draw.text((cx + 28, card_y + 52), tag, font=f_tag, fill=(*border[:3], 255))

        t_lines = _wrap_text(draw, stitle, f_card_t, card_w - 56, max_lines=2)
        ty = card_y + 108
        for ln in t_lines:
            draw.text((cx + 28, ty), ln, font=f_card_t, fill=(245, 247, 250, 255))
            tb = draw.textbbox((0, 0), ln, font=f_card_t)
            ty += (tb[3] - tb[1]) + 14

        ty += 16
        d_lines = _wrap_text(draw, sdesc, f_card_d, card_w - 56, max_lines=4)
        for ln in d_lines:
            draw.text((cx + 28, ty), ln, font=f_card_d, fill=(182, 192, 210, 255))
            db = draw.textbbox((0, 0), ln, font=f_card_d)
            ty += (db[3] - db[1]) + 10

        # Arrow connector to next card
        if not is_last:
            ay = card_y + card_h // 2
            ax0 = cx + card_w + 10
            ax1 = cx + card_w + gap - 14
            draw.line([(ax0, ay), (ax1, ay)], fill=accent, width=6)
            draw.polygon([(ax1 + 8, ay), (ax1 - 12, ay - 14), (ax1 - 12, ay + 14)], fill=accent)

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def render_vme_graphic_png(
    spec: Mapping[str, Any],
    *,
    artifacts: Any = None,
) -> tuple[bytes, dict[str, Any]]:
    """Render a deterministic RGBA PNG graphic plate for a VME timeline."""

    if not isinstance(spec, Mapping):
        raise ValueError("graphic spec must be an object")
    template = str(spec.get("template", "") or "").strip().lower()
    if template not in GRAPHIC_TEMPLATES:
        raise ValueError(
            f"graphic template must be one of: {', '.join(GRAPHIC_TEMPLATES)}"
        )
    width = _bounded_int(spec.get("width"), "width", 1920, 320, 3840)
    height = _bounded_int(spec.get("height"), "height", 1080, 180, 2160)

    if template == "lower_third":
        img = _render_lower_third(spec, width, height)
    elif template == "hero_card":
        img = _render_hero_card(spec, width, height, artifacts=artifacts)
    elif template == "spotlight_frame":
        img = _render_spotlight_frame(spec, width, height)
    else:
        img = _render_flow_card(spec, width, height)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    return raw, {
        "template": template,
        "width": width,
        "height": height,
        "media_type": "image/png",
        "size_bytes": len(raw),
    }


__all__ = [
    "GRAPHIC_TEMPLATES",
    "render_vme_graphic_png",
]
