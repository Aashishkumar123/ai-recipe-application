"""Public sharing: link codes, safe recipe HTML for public pages, and the link-preview image.

Recipe HTML is saved by the browser, so it can't be trusted on a page other people open:
`safe_recipe_html` keeps only the markup recipe cards use.

The preview image (1200×630, what chat apps and social sites show for a link) is drawn here
with Pillow — recipe photos on the right, the title on a brand-coloured panel — and cached
in media storage keyed by its content, so it's only redrawn when something changes.
"""
import hashlib
import html as html_lib
import json
import re
import secrets
from io import BytesIO
from urllib.parse import urlparse

import httpx
import nh3
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from loguru import logger
from PIL import Image, ImageDraw, ImageFont, ImageOps

# ── Link codes ────────────────────────────────────────────────

def new_share_token() -> str:
    return secrets.token_urlsafe(9)   # 12 characters, unguessable


# ── Safe recipe HTML ──────────────────────────────────────────

_TAGS = {
    "h1", "h2", "h3", "h4", "p", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td",
    "div", "span", "strong", "em", "b", "i", "a", "br", "hr", "sup", "sub", "small",
}
_ATTRIBUTES = {"*": {"class", "title", "role", "aria-label", "aria-hidden", "style"}, "a": {"href", "target"}}


def safe_recipe_html(html: str) -> str:
    """Recipe card markup with scripts, handlers, forms, buttons and odd URLs removed."""
    return nh3.clean(
        str(html or ""),
        tags=_TAGS,
        clean_content_tags={"script", "style", "button", "form", "iframe", "object", "embed", "svg", "template", "textarea"},
        attributes=_ATTRIBUTES,
        generic_attribute_prefixes={"data-"},
        filter_style_properties={"width"},   # the nutrition calorie bar
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer nofollow",
    )


# ── Preview image ─────────────────────────────────────────────

WIDTH, HEIGHT = 1200, 630
PANEL = 560                            # left text panel
BRAND = (225, 29, 72)                  # rose-600
BRAND_DARK = (159, 18, 57)             # rose-800
PHOTO_HOSTS = ("unsplash.com",)        # recipe photos only ever come from Unsplash (see FoodImageCache)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


def _drawable(text: str) -> str:
    """The bundled font has no emoji or CJK glyphs; drop what it can't draw."""
    text = "".join(ch for ch in str(text) if ord(ch) < 0x2500)
    return " ".join(text.split())


def _wrap(draw, text: str, font, width: int, max_lines: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
            continue
        if line:
            lines.append(line)
        line = word
        if len(lines) == max_lines:
            break
    if line and len(lines) < max_lines:
        lines.append(line)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def photo_url(url: str, width: int) -> str:
    """Unsplash serves any size: cached photos are 400px thumbnails, ask for a bigger one where it shows large."""
    if urlparse(url or "").hostname != "images.unsplash.com":
        return url
    return re.sub(r"([?&])w=\d+", rf"\g<1>w={width}", url) if re.search(r"[?&]w=\d+", url) else url


def _fetch_photo(url: str) -> Image.Image | None:
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(PHOTO_HOSTS):
        return None
    url = photo_url(url, 900)
    try:
        res = httpx.get(url, timeout=6, follow_redirects=True)
        res.raise_for_status()
        return Image.open(BytesIO(res.content)).convert("RGB")
    except Exception:
        logger.info("preview photo unavailable | url={}", url[:120])
        return None


def _photo_slots(count: int) -> list[tuple[int, int, int, int]]:
    """Boxes (x, y, w, h) on the right-hand side for 1–4 photos, 4px gutters."""
    x, w, g = PANEL, WIDTH - PANEL, 4
    half_w, half_h = (w - g) // 2, (HEIGHT - g) // 2
    if count == 1:
        return [(x, 0, w, HEIGHT)]
    if count == 2:
        return [(x, 0, half_w, HEIGHT), (x + half_w + g, 0, half_w, HEIGHT)]
    if count == 3:
        return [(x, 0, half_w, HEIGHT), (x + half_w + g, 0, half_w, half_h), (x + half_w + g, half_h + g, half_w, half_h)]
    return [(x, 0, half_w, half_h), (x + half_w + g, 0, half_w, half_h),
            (x, half_h + g, half_w, half_h), (x + half_w + g, half_h + g, half_w, half_h)]


def draw_preview(label: str, title: str, subtitle: str, photo_urls: list[str], names: list[str]) -> bytes:
    img = Image.new("RGB", (WIDTH, HEIGHT), (255, 241, 242))
    draw = ImageDraw.Draw(img)

    # Right: photos, or the recipe names on a soft background when there are none
    photos = [p for p in (_fetch_photo(u) for u in photo_urls[:4]) if p]
    if photos:
        for photo, (x, y, w, h) in zip(photos, _photo_slots(len(photos))):
            img.paste(ImageOps.fit(photo, (w, h), Image.LANCZOS), (x, y))
    elif not names:
        # Empty collection: a plate
        cx, cy = PANEL + (WIDTH - PANEL) // 2, HEIGHT // 2
        for radius, colour in ((200, (254, 205, 211)), (182, (255, 255, 255)), (130, (255, 241, 242)), (128, (255, 255, 255))):
            draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=colour)
        draw.rounded_rectangle((cx - 262, cy - 110, cx - 248, cy + 110), radius=7, fill=(253, 164, 175))   # fork
        draw.rounded_rectangle((cx + 248, cy - 110, cx + 262, cy + 110), radius=7, fill=(253, 164, 175))   # knife
    else:
        y = 150
        for name in names[:5]:
            for line in _wrap(draw, _drawable(name), _font(34), WIDTH - PANEL - 140, 1):
                draw.ellipse((PANEL + 70, y + 14, PANEL + 82, y + 26), fill=BRAND)
                draw.text((PANEL + 100, y), line, font=_font(34), fill=(76, 5, 25))
            y += 70

    # Left: brand panel with a soft vertical gradient
    for row in range(HEIGHT):
        t = row / HEIGHT
        colour = tuple(round(BRAND[i] + (BRAND_DARK[i] - BRAND[i]) * t) for i in range(3))
        draw.line([(0, row), (PANEL, row)], fill=colour)

    x, white = 64, (255, 255, 255)
    draw.text((x, 64), _drawable(label).upper(), font=_font(24), fill=(255, 205, 214))
    title_font = _font(60 if len(title) < 28 else 50)
    y = 112
    for line in _wrap(draw, _drawable(title) or "Recipes", title_font, PANEL - 2 * x, 3):
        draw.text((x, y), line, font=title_font, fill=white, stroke_width=1, stroke_fill=white)
        y += title_font.size + 14
    for line in _wrap(draw, _drawable(subtitle), _font(28), PANEL - 2 * x, 2):
        draw.text((x, y + 14), line, font=_font(28), fill=(255, 228, 233))
        y += 38

    # Footer: logo mark + name
    draw.rounded_rectangle((x, HEIGHT - 112, x + 48, HEIGHT - 64), radius=12, fill=white)
    draw.ellipse((x + 12, HEIGHT - 100, x + 36, HEIGHT - 76), outline=BRAND, width=5)
    draw.text((x + 66, HEIGHT - 104), "Recipe Chef", font=_font(32), fill=white, stroke_width=1, stroke_fill=white)

    out = BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def preview_png(label: str, title: str, subtitle: str, photo_urls: list[str], names: list[str]) -> bytes:
    """The preview image, drawn once per distinct content and kept in media storage."""
    key = hashlib.sha256(json.dumps([label, title, subtitle, photo_urls[:4], names[:5]]).encode()).hexdigest()[:20]
    path = f"previews/{key}.png"
    if default_storage.exists(path):
        with default_storage.open(path, "rb") as f:
            return f.read()
    png = draw_preview(label, title, subtitle, photo_urls, names)
    try:
        default_storage.save(path, ContentFile(png))
    except Exception:
        logger.exception("couldn't cache preview image | path={}", path)
    return png


def describe(recipe) -> str:
    """"Italian · 35 min · Serves 4" for a saved recipe."""
    parts = [recipe.cuisine, f"{recipe.total_minutes} min" if recipe.total_minutes else "",
             f"Serves {recipe.servings}" if recipe.servings else "", recipe.difficulty]
    return " · ".join(p for p in parts if p)


def first_paragraph(html: str) -> str:
    """The recipe's one-line description from its saved card, for link previews."""
    for p in re.findall(r"<p[^>]*>(.*?)</p>", html or "", re.S | re.I):
        text = " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", p)).split())
        if len(text) > 30 and not re.search(r"\b(Prep|Cook|Serves|Difficulty):", text):
            return text[:200]
    return ""
