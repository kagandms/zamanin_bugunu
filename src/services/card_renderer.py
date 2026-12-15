"""Deterministic editorial infographic card renderer ("Tarih Dosyası").

Renders a 1080x1350 PNG using only the supplied (already verified) data.
No text is generated here: every string comes from ``HistoryCardData``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from src.core.logger import logger
from src.services.source_context import complete_sentences

WIDTH, HEIGHT = 1080, 1350
LEFT, RIGHT = 60, 1020

BG = "#F6F0E4"
BG_TOP = "#F8F3E8"
BG_BOTTOM = "#EFE6D5"
FRAME = "#D5C3A1"
SURFACE = "#ECE2CF"
BORDER = "#D5C3A1"
TEXT = "#1C232B"
TEXT_SEC = "#333C46"
TEXT_MUTED = "#6E6659"
TEXT_CTX = "#1E252D"
GOLD = "#A8722A"
BRAND_DARK = "#8C5A1E"
PILL_FILL = "#EFE2CA"
PILL_BORDER = "#B37D36"
PILL_TEXT = "#7A4E16"
RAIL_FILL = "#B37D36"
PHOTO_BORDER = "#CBB896"
PANEL = "#EAE0CC"
PANEL_GRID = "#DDD0B6"
PANEL_YEAR = "#D6C7AA"

MIN_CROP_ASPECT = 1.4     # narrower photos lose too much to cropping in the 960x520 frame
HEADLINE_TOP = 784        # headline starts right below the photo frame (240..759)
BODY_BOTTOM_LIMIT = 1152  # headline + ARKA PLAN box must end above the timeline (~1165)
CTX_FILL = "#EAE0CC"
CTX_BORDER = "#CBB896"
CTX_LABEL = "#7A4E16"
_CTX_BODY_OFFSET = 60     # box top -> first body line (label block + gap)
_CTX_PAD_BOTTOM = 18

# topic -> (text/border colour, pill fill); warm archival palette, no red/pink
TOPIC_COLORS = {
    "SIYASET": ("#7A4E16", "#EFE2CA"),
    "SAVAS_ASKERI": ("#6B4A23", "#ECE0CA"),
    "BILIM_TEKNOLOJI": ("#4E5B52", "#E4EAE3"),
    "KULTUR_SANAT": ("#6B4E3D", "#EFE3D5"),
    "AFET_DEPREM": ("#7D4E24", "#F0E1CE"),
    "GENEL": ("#7A4E16", "#EFE2CA"),
}
TOPIC_LABELS = {
    "SIYASET": "SİYASET",
    "SAVAS_ASKERI": "ASKERÎ TARİH",
    "BILIM_TEKNOLOJI": "BİLİM & TEKNOLOJİ",
    "KULTUR_SANAT": "KÜLTÜR & SANAT",
    "AFET_DEPREM": "AFET & DEPREM",
    "GENEL": "TARİH",
}

_BOLD_PATHS = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]
_REGULAR_PATHS = [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]

_TR_MONTHS = [
    "OCAK", "ŞUBAT", "MART", "NİSAN", "MAYIS", "HAZİRAN",
    "TEMMUZ", "AĞUSTOS", "EYLÜL", "EKİM", "KASIM", "ARALIK",
]


@dataclass(frozen=True)
class HistoryCardData:
    formatted_date: str
    event_year: int | None
    topic_category: str
    headline: str
    context_text: str | None = None
    photo_path: str | None = None
    reference_year: int | None = None
    source_label: str = "Kaynak: Vikipedi"
    brand_handle: str = "@zamaninbugunu"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def format_turkish_display_date(formatted_date: str) -> str:
    """'24.11.2015' -> '24 KASIM 2015'. Malformed input is returned upper-cased as-is."""
    raw = (formatted_date or "").strip()
    parts = raw.split(".")
    if len(parts) == 3 and all(p.strip().isdigit() for p in parts):
        day, month, year = (int(p) for p in parts)
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{day} {_TR_MONTHS[month - 1]} {year}"
    return _turkish_upper(raw)


def _turkish_upper(text: str) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper()


def _load_font(paths: list[str], size: int):
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _bold(size: int):
    return _load_font(_BOLD_PATHS, size)


def _regular(size: int):
    return _load_font(_REGULAR_PATHS, size)


def _text_w(draw: ImageDraw.ImageDraw, text: str, font) -> int:
    if not text:
        return 0
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words = (text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if _text_w(draw, trial, font) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _ellipsize(draw, line: str, font, max_width: int) -> str:
    while line and _text_w(draw, line + "…", font) > max_width:
        line = line[:-1].rstrip()
    return line + "…"


def _fit_lines(draw, text, font, max_width, max_lines) -> list[str]:
    lines = _wrap(draw, text, font, max_width)
    # Break over-long single words that exceed the width (last resort).
    fixed: list[str] = []
    for ln in lines:
        while _text_w(draw, ln, font) > max_width and len(ln) > 1:
            cut = len(ln)
            while cut > 1 and _text_w(draw, ln[:cut], font) > max_width:
                cut -= 1
            fixed.append(ln[:cut])
            ln = ln[cut:]
        fixed.append(ln)
    lines = fixed
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _ellipsize(draw, lines[-1], font, max_width)
    return lines


def _blend(c1: str, c2: str, t: float) -> tuple[int, int, int]:
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _spaced(draw, xy, text, font, fill, spacing=2) -> int:
    """Draw letter-spaced text; return end x."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += _text_w(draw, ch, font) if ch != " " else int(font.size * 0.3 if hasattr(font, "size") else 6)
        x += spacing
    return int(x)


def _spaced_width(draw, text, font, spacing=2) -> int:
    w = 0
    for ch in text:
        w += _text_w(draw, ch, font) if ch != " " else int(font.size * 0.3 if hasattr(font, "size") else 6)
        w += spacing
    return w


# --------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------
def _background() -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    d = ImageDraw.Draw(img)
    top, bottom = _blend(BG_TOP, BG_BOTTOM, 0.0), _blend(BG_TOP, BG_BOTTOM, 1.0)
    for y in range(HEIGHT):
        t = y / (HEIGHT - 1)
        col = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        d.line([(0, y), (WIDTH, y)], fill=col)
    d.rectangle([28, 28, WIDTH - 28, HEIGHT - 28], outline=FRAME, width=2)
    d.rectangle([36, 36, WIDTH - 36, HEIGHT - 36], outline=_blend(FRAME, BG, 0.6), width=1)
    return img


def _draw_brand_bar(draw, data: HistoryCardData, accent: tuple[str, str]) -> None:
    accent_col, accent_fill = accent
    f_brand = _bold(22)
    x_end = _spaced(draw, (LEFT, 60), "ZAMANIN BUGÜNÜ", f_brand, BRAND_DARK, spacing=3)
    draw.ellipse([x_end + 12, 70, x_end + 18, 76], fill=TEXT_MUTED)
    _spaced(draw, (x_end + 30, 60), "TARİHTE BUGÜN", _regular(22), TEXT_MUTED, spacing=3)

    label = TOPIC_LABELS.get(data.topic_category, TOPIC_LABELS["GENEL"])
    f_badge = _bold(20)
    tw = _text_w(draw, label, f_badge)
    pw, ph = tw + 40, 40
    x1, y0 = RIGHT, 56
    draw.rounded_rectangle([x1 - pw, y0, x1, y0 + ph], radius=20, fill=accent_fill, outline=accent_col, width=2)
    draw.text((x1 - pw + 20, y0 + 8), label, font=f_badge, fill=accent_col)
    draw.line([(LEFT, 118), (RIGHT, 118)], fill=BORDER, width=1)


def _draw_hero(draw, data: HistoryCardData) -> None:
    text = format_turkish_display_date(data.formatted_date)
    size = 56
    font = _bold(size)
    while _text_w(draw, text, font) > 640 and size > 32:
        size -= 2
        font = _bold(size)
    draw.text((LEFT, 140), text, font=font, fill=TEXT)

    if data.event_year is not None:
        ref = data.reference_year if data.reference_year is not None else datetime.now().year
        diff = ref - data.event_year
        if diff > 0:
            label = f"{diff} YIL ÖNCE"
            f = _bold(26)
            tw = _text_w(draw, label, f)
            pw, ph = tw + 44, 54
            y0 = 150
            draw.rounded_rectangle([RIGHT - pw, y0, RIGHT, y0 + ph], radius=27,
                                   fill=PILL_FILL, outline=PILL_BORDER, width=2)
            draw.text((RIGHT - pw + 22, y0 + 12), label, font=f, fill=PILL_TEXT)


def _rounded_mask(size, radius) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return m


def _load_photo(path: str | None) -> Image.Image | None:
    if not path:
        return None
    try:
        if not os.path.isfile(path):
            return None
        with Image.open(path) as im:
            im.load()
            return im.convert("RGB")
    except Exception:
        return None


def _fit_photo(photo: Image.Image, width: int, height: int) -> Image.Image:
    """Fill the frame; a portrait or square photo is shown whole over a soft copy so no head is cut off."""
    if photo.width / photo.height >= MIN_CROP_ASPECT:
        return ImageOps.fit(photo, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.3))
    backdrop = ImageOps.fit(photo, (width, height)).filter(ImageFilter.GaussianBlur(28))
    backdrop = Image.blend(backdrop, Image.new("RGB", (width, height), PANEL), 0.55)
    whole = ImageOps.contain(photo, (width, height), method=Image.Resampling.LANCZOS)
    backdrop.paste(whole, ((width - whole.width) // 2, (height - whole.height) // 2))
    return backdrop


def _draw_photo_frame(img: Image.Image, data: HistoryCardData) -> None:
    x0, y0, w, h = LEFT, 240, RIGHT - LEFT, 520
    photo = _load_photo(data.photo_path)
    if photo is not None:
        fitted = _fit_photo(photo, w, h)
        # very light warm bottom-edge polish; photo stays bright and natural
        grad = Image.new("L", (w, h), 0)
        gd = ImageDraw.Draw(grad)
        start = int(h * 0.90)
        for y in range(start, h):
            gd.line([(0, y), (w, y)], fill=int(40 * (y - start) / (h - start)))
        fitted.paste(Image.new("RGB", (w, h), BG), (0, 0), grad)
        img.paste(fitted, (x0, y0), _rounded_mask((w, h), 16))
    else:
        panel = Image.new("RGB", (w, h), PANEL)
        pd = ImageDraw.Draw(panel)
        for gx in range(0, w, 60):
            pd.line([(gx, 0), (gx, h)], fill=PANEL_GRID, width=1)
        for gy in range(0, h, 60):
            pd.line([(0, gy), (w, gy)], fill=PANEL_GRID, width=1)
        year_txt = str(data.event_year) if data.event_year is not None else "TARİH"
        size = 300
        font = _bold(size)
        while _text_w(pd, year_txt, font) > w - 80 and size > 60:
            size -= 20
            font = _bold(size)
        bb = pd.textbbox((0, 0), year_txt, font=font)
        tx = (w - (bb[2] - bb[0])) // 2 - bb[0]
        ty = (h - (bb[3] - bb[1])) // 2 - bb[1]
        pd.text((tx, ty), year_txt, font=font, fill=PANEL_YEAR)
        img.paste(panel, (x0, y0), _rounded_mask((w, h), 16))
    ImageDraw.Draw(img).rounded_rectangle([x0, y0, x0 + w - 1, y0 + h - 1], radius=16,
                                          outline=PHOTO_BORDER, width=1)


_ELLIPSIS_END = re.compile(r"(?:\.\.\.|…)\s*$")
_CTX_MAX_LINES = 4


def _context_sentences(text: str) -> tuple[str, ...]:
    sentences = complete_sentences(text)
    if sentences:
        return sentences
    return () if _ELLIPSIS_END.search(text) else (text,)


def fit_context(draw, text: str, max_width: int):
    """Font, size and lines for the ARKA PLAN body: the whole text, else only whole sentences.

    A text that does not fit is never cut mid-sentence: it ends at the last whole sentence that fits;
    when not even the first one fits, the shortest whole sentence is used (a smaller font as a last
    resort). With nothing that fits, no lines are returned and the box is left out.
    """
    for size in (27, 24):
        font = _regular(size)
        lines = _wrap(draw, text, font, max_width)
        if len(lines) <= _CTX_MAX_LINES and not _ELLIPSIS_END.search(text):
            return font, size, lines
    sentences = _context_sentences(text)
    font = _regular(24)
    best: list[str] = []
    for count in range(1, len(sentences) + 1):
        lines = _wrap(draw, " ".join(sentences[:count]), font, max_width)
        if len(lines) > _CTX_MAX_LINES:
            break
        best = lines
    if best:
        return font, 24, best
    for size in (24, 22, 20):
        font = _regular(size)
        fitting = [s for s in sentences if len(_wrap(draw, s, font, max_width)) <= _CTX_MAX_LINES]
        if fitting:
            return font, size, _wrap(draw, min(fitting, key=len), font, max_width)
    return None, 0, []


_HEAD_MAX_LINES = 5
_HEAD_MAX_W = 1010 - 82
_HEAD_GAP = 22


@dataclass(frozen=True)
class TextLayout:
    """Where the headline and the ARKA PLAN box go; ``headline_status`` says how the headline was fitted."""
    headline_font: object
    headline_size: int
    headline_lines: list[str]
    headline_lh: int
    headline_status: str  # fit | sentences | shrunk | cut
    ctx_font: object
    ctx_size: int
    ctx_lines: list[str]
    ctx_lh: int
    box_h: int

    @property
    def has_ctx(self) -> bool:
        return bool(self.ctx_lines)


def fit_headline(draw, text: str, head_limit: int, start_size: int):
    """Font, size, lines, line height and status for the headline.

    In order: the whole text from ``start_size`` down to the template floor of 26 px; the last whole
    sentences that fit at 26 px; the first sentence alone below the floor (24, 22, 20 px). Only when
    none of that fits is the text cut with an ellipsis, and ``status`` is then "cut".
    """
    def lines_for(size: int, candidate: str):
        font = _bold(size)
        lines = _wrap(draw, candidate, font, _HEAD_MAX_W)
        lh = int(size * 1.32)
        return font, lines, lh, len(lines) <= _HEAD_MAX_LINES and len(lines) * lh <= head_limit

    cut_upstream = bool(_ELLIPSIS_END.search(text))
    if not cut_upstream:
        for size in range(start_size, 25, -2):
            font, lines, lh, ok = lines_for(size, text)
            if ok:
                return font, size, lines, lh, "fit"
    sentences = complete_sentences(text)
    best = None
    for count in range(1, len(sentences) + 1):
        font, lines, lh, ok = lines_for(26, " ".join(sentences[:count]))
        if not ok:
            break
        best = (font, 26, lines, lh, "sentences")
    if best:
        return best
    first = sentences[0] if sentences else text
    for size in (24, 22, 20):
        font, lines, lh, ok = lines_for(size, first)
        if ok:
            return font, size, lines, lh, "shrunk"
    font = _bold(26)
    lh = int(26 * 1.32)
    lines = _fit_lines(draw, text, font, _HEAD_MAX_W, max(1, min(_HEAD_MAX_LINES, head_limit // lh)))
    return font, 26, lines, lh, "cut"


def layout_text(draw, headline: str, context_text: str | None) -> TextLayout:
    """Size the ARKA PLAN box first: its height is what the headline has to give up."""
    ctx_font, ctx_size, ctx_lines = None, 0, []
    text = (context_text or "").strip()
    if text:
        ctx_font, ctx_size, ctx_lines = fit_context(draw, text, (RIGHT - LEFT) - 56)
    ctx_lh = int(ctx_size * 1.35)
    box_h = _CTX_BODY_OFFSET + len(ctx_lines) * ctx_lh + _CTX_PAD_BOTTOM if ctx_lines else 0
    head_limit = BODY_BOTTOM_LIMIT - HEADLINE_TOP - ((_HEAD_GAP + box_h) if ctx_lines else 0)
    font, size, lines, lh, status = fit_headline(draw, headline, head_limit, 34 if ctx_lines else 40)
    if status == "cut":
        logger.warning("Card headline does not fit in one sentence ({} chars); cut with an ellipsis.", len(headline))
    return TextLayout(font, size, lines, lh, status, ctx_font, ctx_size, ctx_lines, ctx_lh, box_h)


def _draw_headline_and_context(draw, data: HistoryCardData) -> None:
    top = HEADLINE_TOP
    gap = _HEAD_GAP
    layout = layout_text(draw, data.headline, data.context_text)
    has_ctx, box_h, ctx_font, ctx_lines, ctx_lh = (
        layout.has_ctx, layout.box_h, layout.ctx_font, layout.ctx_lines, layout.ctx_lh)
    font, lines, lh = layout.headline_font, layout.headline_lines, layout.headline_lh

    for i, ln in enumerate(lines):
        draw.text((82, top + i * lh), ln, font=font, fill=TEXT)
    head_bottom = top + len(lines) * lh
    draw.rounded_rectangle([LEFT, top + 4, LEFT + 5, head_bottom - 6], radius=2, fill=GOLD)

    if not has_ctx:
        return

    box_top = min(head_bottom + gap, BODY_BOTTOM_LIMIT - box_h)
    box_bottom = box_top + box_h
    draw.rounded_rectangle([LEFT, box_top, RIGHT, box_bottom], radius=14,
                           fill=CTX_FILL, outline=CTX_BORDER, width=2)
    # 4px bronze accent bar, inset inside the left border and clear of the rounded corners
    draw.rounded_rectangle([LEFT + 2, box_top + 14, LEFT + 5, box_bottom - 14], radius=2, fill=GOLD)
    _spaced(draw, (LEFT + 28, box_top + 22), "ARKA PLAN", _bold(20), CTX_LABEL, spacing=2)
    y = box_top + _CTX_BODY_OFFSET
    for ln in ctx_lines:
        draw.text((LEFT + 28, y), ln, font=ctx_font, fill=TEXT_CTX)
        y += ctx_lh


def _timeline_range(event_year: int, reference_year: int) -> tuple[int, int]:
    if event_year >= 2000:
        start = 2000
    elif event_year >= 1800:
        start = (event_year // 100) * 100
    else:
        start = (event_year // 100) * 100
    end = max(reference_year, start + 100) if reference_year <= start else reference_year
    if end <= event_year:
        end = start + 100
    return start, end


def _draw_timeline(draw, data: HistoryCardData) -> None:
    if data.event_year is None:
        return
    ref = data.reference_year if data.reference_year is not None else datetime.now().year
    start, end = _timeline_range(data.event_year, ref)
    x0, x1, ry = LEFT + 40, RIGHT - 40, 1218
    draw.line([(x0, ry), (x1, ry)], fill=BORDER, width=3)
    for x in (x0, x1):
        draw.line([(x, ry - 7), (x, ry + 7)], fill=TEXT_MUTED, width=2)
    f_end = _regular(18)
    s_txt, e_txt = str(start), str(end)
    draw.text((x0 - _text_w(draw, s_txt, f_end) // 2, ry + 14), s_txt, font=f_end, fill=TEXT_MUTED)
    draw.text((x1 - _text_w(draw, e_txt, f_end) // 2, ry + 14), e_txt, font=f_end, fill=TEXT_MUTED)

    frac = (data.event_year - start) / max(1, end - start)
    frac = min(1.0, max(0.0, frac))
    nx = int(x0 + (x1 - x0) * frac)
    draw.line([(x0, ry), (nx, ry)], fill=RAIL_FILL, width=3)
    for r, col in ((16, "#EBDDBF"), (11, BG)):
        draw.ellipse([nx - r, ry - r, nx + r, ry + r], fill=col)
    draw.ellipse([nx - 7, ry - 7, nx + 7, ry + 7], fill=GOLD)
    f_year = _bold(24)
    ytxt = str(data.event_year)
    yw = _text_w(draw, ytxt, f_year)
    tx = min(max(nx - yw // 2, LEFT), RIGHT - yw)
    draw.text((tx, ry - 52), ytxt, font=f_year, fill=PILL_TEXT)


def _draw_footer(draw, data: HistoryCardData) -> None:
    draw.line([(LEFT, 1260), (RIGHT, 1260)], fill=BORDER, width=1)
    f = _regular(18)
    draw.text((LEFT, 1280), data.source_label, font=f, fill=TEXT_MUTED)
    right_txt = f"Dün yaşandı, bugün hatırla.  ·  {data.brand_handle}"
    draw.text((RIGHT - _text_w(draw, right_txt, f), 1280), right_txt, font=f, fill=TEXT_SEC)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def render_history_card(data: HistoryCardData, output_path: str | Path) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    accent = TOPIC_COLORS.get(data.topic_category, TOPIC_COLORS["GENEL"])
    img = _background()
    draw = ImageDraw.Draw(img)

    _draw_brand_bar(draw, data, accent)
    _draw_hero(draw, data)
    _draw_photo_frame(img, data)
    draw = ImageDraw.Draw(img)
    _draw_headline_and_context(draw, data)
    _draw_timeline(draw, data)
    _draw_footer(draw, data)

    img.save(out, format="PNG", optimize=True)
    return out
