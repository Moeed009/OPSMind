"""Generate vertical 9:16 (1080x1920) AI social Reels/Video MP4 posts from drafted copy."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import imageio.v2 as imageio
import numpy as np
from PIL import Image, ImageDraw, ImageFont

REEL_WIDTH = 1080
REEL_HEIGHT = 1920
REEL_FPS = 24
SLIDE_SECONDS = 3.0
CROSSFADE_FRAMES = 10

_BG_DARK = (20, 18, 17)
_BG_CREAM = (247, 244, 238)
_SURFACE = (34, 31, 29)
_ACCENT = (200, 67, 35)
_WHITE = (255, 255, 255)
_MUTED = (200, 194, 186)
_INK = (27, 25, 23)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 8,
) -> list[str]:
    words = text.split()
    lines: list[str] = []
    curr = ""
    for word in words:
        trial = f"{curr} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            curr = trial
        else:
            if curr:
                lines.append(curr)
                if len(lines) >= max_lines:
                    return lines
            curr = word
    if curr and len(lines) < max_lines:
        lines.append(curr)
    return lines


def split_post_into_slides(post_text: str, brand_name: str = "Coreflow") -> list[dict[str, str]]:
    """Split an AI-drafted social post into 4 crisp vertical Reels slides."""
    cleaned = re.sub(r"[*_`#]+", " ", post_text or "").strip()
    hashtags = re.findall(r"#[A-Za-z0-9_]+", post_text or "")
    hashtag_line = " ".join(hashtags[:5]) if hashtags else f"#{brand_name} #AI #Automation"

    raw_chunks = [
        re.sub(r"^[\-\u2022\d\.\)\s]+", "", p).strip()
        for p in re.split(r"\n+", cleaned)
        if p.strip()
    ]
    if len(raw_chunks) < 2:
        raw_chunks = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]

    hook = raw_chunks[0][:140] if raw_chunks else f"Automate your operations with {brand_name}"
    point_1 = raw_chunks[1][:180] if len(raw_chunks) > 1 else "AI-powered workflows grounded in your company knowledge."
    point_2 = raw_chunks[2][:180] if len(raw_chunks) > 2 else "Human-in-the-loop approvals keep every action safe."
    cta = raw_chunks[3][:160] if len(raw_chunks) > 3 else f"Follow {brand_name} for daily automation insights."

    return [
        {"eyebrow": brand_name.upper(), "title": hook, "footer": "Swipe / Watch to learn more", "dark": "1"},
        {"eyebrow": "KEY TAKEAWAY 01", "title": point_1, "footer": brand_name, "dark": "0"},
        {"eyebrow": "KEY TAKEAWAY 02", "title": point_2, "footer": brand_name, "dark": "1"},
        {"eyebrow": "GET STARTED", "title": cta, "footer": hashtag_line, "dark": "1"},
    ]


def _render_slide(slide: dict[str, str], slide_index: int, total_slides: int) -> np.ndarray:
    dark = slide.get("dark") == "1"
    bg = _BG_DARK if dark else _BG_CREAM
    fg = _WHITE if dark else _INK
    sub_fg = _MUTED if dark else (107, 101, 94)

    img = Image.new("RGB", (REEL_WIDTH, REEL_HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    # Top terracotta bar + step indicators
    draw.rectangle([(0, 0), (REEL_WIDTH, 14)], fill=_ACCENT)
    seg_gap = 14
    seg_w = (REEL_WIDTH - 140 - seg_gap * (total_slides - 1)) // total_slides
    for idx in range(total_slides):
        x0 = 70 + idx * (seg_w + seg_gap)
        col = _ACCENT if idx <= slide_index else ((64, 59, 55) if dark else (216, 209, 198))
        draw.rounded_rectangle([(x0, 70), (x0 + seg_w, 80)], radius=5, fill=col)

    # Eyebrow badge
    f_eyebrow = _load_font(34, bold=True)
    eyebrow = slide["eyebrow"]
    ew = int(draw.textlength(eyebrow, font=f_eyebrow)) + 56
    draw.rounded_rectangle([(80, 420), (80 + ew, 492)], radius=36, fill=_ACCENT)
    draw.text((108, 436), eyebrow, font=f_eyebrow, fill=_WHITE)

    # Main kinetic text
    f_title = _load_font(64, bold=True)
    lines = _wrap_lines(draw, slide["title"], f_title, REEL_WIDTH - 160, max_lines=7)
    y = 560
    for line in lines:
        draw.text((80, y), line, font=f_title, fill=fg)
        y += 86

    # Bottom footer card
    f_footer = _load_font(34, bold=False)
    footer_lines = _wrap_lines(draw, slide["footer"], f_footer, REEL_WIDTH - 200, max_lines=2)
    draw.rounded_rectangle(
        [(70, REEL_HEIGHT - 280), (REEL_WIDTH - 70, REEL_HEIGHT - 120)],
        radius=24,
        fill=_SURFACE if dark else (238, 233, 224),
    )
    fy = REEL_HEIGHT - 245
    for fl in footer_lines:
        draw.text((104, fy), fl, font=f_footer, fill=sub_fg)
        fy += 46

    return np.asarray(img)


def generate_social_reel_mp4(post_text: str, *, brand_name: str = "Coreflow") -> bytes:
    """Render a vertical 9:16 H.264 MP4 video suitable for Instagram Reels & Facebook Video."""
    slides = split_post_into_slides(post_text, brand_name=brand_name)
    slide_arrays = [_render_slide(s, idx, len(slides)) for idx, s in enumerate(slides)]
    frames_per_slide = int(round(SLIDE_SECONDS * REEL_FPS))

    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        writer = imageio.get_writer(
            str(tmp_path),
            fps=REEL_FPS,
            codec="libx264",
            quality=7,
            pixelformat="yuv420p",
            macro_block_size=None,
        )
        try:
            for idx, arr in enumerate(slide_arrays):
                has_next = idx < len(slide_arrays) - 1
                hold_count = frames_per_slide - (CROSSFADE_FRAMES if has_next else 0)
                for _ in range(max(1, hold_count)):
                    writer.append_data(arr)
                if has_next:
                    nxt = slide_arrays[idx + 1]
                    for t in range(CROSSFADE_FRAMES):
                        alpha = (t + 1) / (CROSSFADE_FRAMES + 1)
                        blended = np.clip(
                            (1.0 - alpha) * arr.astype(np.float32) + alpha * nxt.astype(np.float32),
                            0,
                            255,
                        ).astype(np.uint8)
                        writer.append_data(blended)
        finally:
            writer.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)
