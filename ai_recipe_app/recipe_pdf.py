"""Recipe → PDF ("Download as PDF" on a recipe).

The page sends the recipe's rendered HTML (so the PDF matches what's on screen: chosen units, scaled
servings). parse_recipe_html() reads it into plain data (title, meta, ingredients, steps, tips,
nutrition, allergens…) and build_pdf() lays that out with Noto fonts, which cover every app language
(Latin, Devanagari for Hindi, Japanese). Text shaping (uharfbuzz) joins Devanagari letters properly.
"""
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

FONT_DIR = Path(__file__).parent / "fonts"

# Parts of the bubble that aren't recipe content (videos, photos, buttons, helper panels)
SKIP_TAGS = {"button", "svg", "script", "style", "img", "video", "iframe", "input", "select", "textarea", "template"}
SKIP_CLASSES = {
    "recipe-videos", "recipe-images-section", "recipe-image-card", "recipe-hero-img", "recipe-hero-placeholder",
    "ing-toolbar", "unit-toggle-wrap", "servings-scaler", "nutrition-split", "nutrition-tip", "nutrition-view-toggle",
    "nutrition-note", "step-detail", "step-loader", "step-tooltip", "signin-nudge", "pantry-use-overlay",
    "bot-model-label", "request-upgrade", "request-error", "skel", "recipe-loading", "off-topic-card",
    "recipe-image-credit", "mt-1.5",
}
VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "col", "embed", "track"}

# Emoji, pictographs, flags and joiners: no font here draws them, and they'd print as boxes
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U0001F1E6-\U0001F1FF☀-➿⬀-⯿⌀-⏿"
    "︎️‍⃣\U000E0000-\U000E007F]"
)
_DEVANAGARI = re.compile("[ऀ-ॿ꣠-ꣿ]")
_CJK = re.compile("[　-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _EMOJI.sub("", text or "")).strip()


# ── A tiny DOM, enough to walk the bubble's HTML ──────────────────────────────

class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent = tag, dict(attrs or {}), [], parent

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def elements(self):
        return [c for c in self.children if isinstance(c, Node)]

    def find_all(self, pred):
        for c in self.elements():
            if pred(c):
                yield c
            yield from c.find_all(pred)

    def find(self, pred):
        return next(self.find_all(pred), None)

    def has_class(self, name) -> bool:
        return name in self.classes


KEEP_CLASSES = {"meal-plan-recipe-btn"}   # meal plan dishes are buttons, but they're the content


def skipped(node: Node) -> bool:
    if node.classes & KEEP_CLASSES:
        return False
    return node.tag in SKIP_TAGS or bool(node.classes & SKIP_CLASSES)


def text_of(node) -> str:
    if isinstance(node, str):
        return node
    if skipped(node):
        return ""
    if node.tag == "br":
        return " "
    return "".join(text_of(c) for c in node.children)


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.cur = self.root
        self.comments: list[str] = []

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in VOID_TAGS:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)

    def handle_comment(self, data):
        self.comments.append(data.strip())


# ── HTML → recipe data ────────────────────────────────────────────────────────

_META_P = re.compile(r"^(Prep|Cook|Serves|Difficulty|Pantry match)\s*:", re.I)


def _new_recipe() -> dict:
    return {"title": "", "country": "", "meta": [], "intro": [], "source": "", "sections": [], "allergens": []}


def _section(recipe, heading=""):
    sec = {"heading": heading, "blocks": []}
    recipe["sections"].append(sec)
    return sec


def _current(recipe):
    return recipe["sections"][-1] if recipe["sections"] else None


def _add_block(recipe, block):
    sec = _current(recipe)
    if sec is None:
        if block["type"] == "text":   # before any heading: the description
            recipe["intro"].extend(block["paras"])
            return
        sec = _section(recipe)
    sec["blocks"].append(block)


def _table_rows(table: Node):
    head, rows = [], []
    for tr in table.find_all(lambda n: n.tag == "tr"):
        cells = [c for c in tr.elements() if c.tag in ("td", "th")]
        values = [clean(text_of(c)) for c in cells]
        if tr.parent is not None and tr.parent.tag == "thead" or (cells and all(c.tag == "th" for c in cells) and not rows):
            head = values
        elif any(values):
            rows.append(values)
    return head, rows


def _walk(node: Node, recipe: dict):
    for child in node.children:
        if isinstance(child, str):
            t = clean(child)
            if t:
                _add_block(recipe, {"type": "text", "paras": [t]})
            continue
        if skipped(child):
            continue
        tag, cls = child.tag, child.classes
        if tag == "h1":
            if not recipe["title"]:
                recipe["title"] = clean(text_of(child))
            else:
                _section(recipe, clean(text_of(child)))
        elif "recipe-country-badge" in cls:
            recipe["country"] = clean(text_of(child))
        elif "recipe-meta" in cls:
            for item in child.find_all(lambda n: n.has_class("recipe-meta-item")):
                val = item.find(lambda n: n.has_class("recipe-meta-item-val"))
                key = item.find(lambda n: n.has_class("recipe-meta-item-key"))
                if val is not None:
                    recipe["meta"].append((clean(text_of(key)) if key is not None else "", clean(text_of(val))))
        elif "recipe-source" in cls:
            recipe["source"] = clean(text_of(child))
        elif tag in ("h2", "h3", "h4"):
            label = child.find(lambda n: n.has_class("h2-label"))
            _section(recipe, clean(text_of(label if label is not None else child)))
        elif "ing-table" in cls or child.find(lambda n: n.has_class("ing-table")) is not None and "ing-table-wrap" in cls:
            table = child if "ing-table" in cls else child.find(lambda n: n.has_class("ing-table"))
            rows = []
            for tr in table.find_all(lambda n: n.tag == "tr" and n.has_class("ing-row")):
                cell = {c: tr.find(lambda n, c=c: n.has_class(c)) for c in ("ing-qty", "ing-name", "ing-prep")}
                rows.append({
                    "qty": clean(text_of(cell["ing-qty"])) if cell["ing-qty"] is not None else "",
                    "name": clean(text_of(cell["ing-name"])) if cell["ing-name"] is not None else "",
                    "prep": clean(text_of(cell["ing-prep"])) if cell["ing-prep"] is not None else "",
                    "missing": tr.has_class("ing-missing"),
                })
            if rows:
                _add_block(recipe, {"type": "ingredients", "rows": rows,
                                    "pantry": any(r["missing"] for r in rows) or bool(table.find(lambda n: n.has_class("ing-status")))})
        elif "nutrition-panel" in cls:
            items = []
            for v in child.find_all(lambda n: n.has_class("nutrition-value")):
                holder = v.parent
                dv = holder.find(lambda n: n.has_class("nutrition-dv")) if holder is not None else None
                items.append((clean(v.attrs.get("data-nutrient") or ""), clean(text_of(v)),
                              clean(text_of(dv)) if dv is not None else ""))
            if items:
                _add_block(recipe, {"type": "nutrition", "items": items})
        elif "allergen-info" in cls:
            chips = [clean(text_of(c)) for c in child.find_all(lambda n: n.has_class("allergen-chip"))]
            chips = [c for c in chips if c]
            if chips:
                recipe["allergens"] = chips
        elif tag == "ol":
            steps = [clean(li.attrs.get("data-step-text") or text_of(li)) for li in child.elements() if li.tag == "li"]
            steps = [s for s in steps if s]
            if steps:
                _add_block(recipe, {"type": "steps", "items": steps})
        elif tag == "ul":
            items = [clean(text_of(li)) for li in child.elements() if li.tag == "li"]
            items = [i for i in items if i]
            if items:
                _add_block(recipe, {"type": "list", "items": items})
        elif tag == "table":
            head, rows = _table_rows(child)
            if rows:
                _add_block(recipe, {"type": "table", "head": head, "rows": rows})
        elif tag in ("p", "blockquote"):
            t = clean(text_of(child))
            if not t:
                continue
            if not recipe["sections"] and _META_P.match(t) and not recipe["meta"]:
                for part in t.split("·"):
                    k, _, v = part.partition(":")
                    if v.strip():
                        recipe["meta"].append((k.strip(), v.strip()))
                continue
            _add_block(recipe, {"type": "note" if tag == "blockquote" else "text", "paras": [t]})
        else:
            _walk(child, recipe)


def parse_recipe_html(html: str, fallback_title: str = "Recipe") -> list[dict]:
    b = _Builder()
    b.feed(html or "")
    b.close()
    blocks = list(b.root.find_all(lambda n: n.has_class("recipe-block")))
    recipes = []
    for root in blocks or [b.root]:
        r = _new_recipe()
        _walk(root, r)
        if r["title"] or r["sections"] or r["intro"]:
            recipes.append(r)
    if not recipes:
        return []
    if not blocks and not recipes[0]["allergens"]:
        # Older saved recipes only carry the AI's allergen keys in a comment
        for c in b.comments:
            if c.startswith("allergens:"):
                keys = [k.strip().replace("_", " ") for k in c.split(":", 1)[1].split(",") if k.strip()]
                recipes[0]["allergens"] = [k.capitalize() for k in keys]
    for r in recipes:
        r["title"] = r["title"] or clean(fallback_title) or "Recipe"
    return recipes


# ── Layout ────────────────────────────────────────────────────────────────────

BRAND = (225, 29, 72)        # brand rose-600
BRAND_SOFT = (255, 241, 242)
INK = (24, 24, 27)
BODY = (63, 63, 70)
MUTED = (113, 113, 122)
LINE = (228, 228, 231)
SOFT = (250, 250, 250)
AMBER_SOFT = (255, 251, 235)
AMBER_LINE = (252, 211, 77)
AMBER_INK = (146, 64, 14)


def _all_text(recipes) -> str:
    parts = []
    for r in recipes:
        parts += [r["title"], r["country"], r["source"], *r["intro"], *r["allergens"]]
        parts += [f"{k} {v}" for k, v in r["meta"]]
        for s in r["sections"]:
            parts.append(s["heading"])
            for b in s["blocks"]:
                parts.append(repr(b))
    return " ".join(parts)


def build_pdf(recipes: list[dict], doc_title: str, site_url: str = "") -> bytes:
    from django.utils.formats import date_format
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    from ui.i18n import gettext as _t   # the request's interface language
    today = date_format(date.today(), "DATE_FORMAT")

    # Which scripts appear (recipe + the PDF's own words in the interface language) → which fonts to load
    text = _all_text(recipes) + doc_title + _t("Made with") + _t("Qty") + _t("Recipe by Recipe Chef") + today
    site_url = (site_url or "").rstrip("/")
    site_display = re.sub(r"^https?://", "", site_url)

    class RecipePDF(FPDF):
        def header(self):
            self.set_font("Noto", "B", 9)
            self.set_text_color(*BRAND)
            self.cell(self.get_string_width("Recipe Chef") + 1, 5, "Recipe Chef", link=site_url or "")
            self.set_x(self.l_margin)
            self.set_font("Noto", "", 8)
            self.set_text_color(*MUTED)
            self.cell(0, 5, clean(doc_title)[:70], align="R", new_x="LMARGIN", new_y="NEXT")
            self.set_draw_color(*LINE)
            self.set_line_width(0.3)
            self.line(self.l_margin, self.get_y() + 1.5, self.w - self.r_margin, self.get_y() + 1.5)
            self.ln(7)

        def footer(self):
            self.set_y(-13)
            self.set_font("Noto", "", 7.5)
            self.set_text_color(*MUTED)
            made_with = _t("Made with") + " "
            self.cell(self.get_string_width(made_with) + 0.2, 5, made_with)
            self.set_font("Noto", "B", 7.5)
            self.set_text_color(*BRAND)
            self.cell(self.get_string_width("Recipe Chef") + 0.5, 5, "Recipe Chef", link=site_url or "")
            if site_display:
                self.set_font("Noto", "", 7.5)
                self.set_text_color(*MUTED)
                self.cell(self.get_string_width(" · ") + 0.2, 5, " · ")
                self.set_text_color(*BRAND)
                self.cell(self.get_string_width(site_display) + 0.5, 5, site_display, link=site_url)
            self.set_font("Noto", "", 7.5)
            self.set_text_color(*MUTED)
            self.cell(0, 5, f"  ·  {today}")
            self.set_x(self.l_margin)
            self.cell(0, 5, f"{self.page_no()} / {{nb}}", align="R")

    pdf = RecipePDF(format="A4")
    pdf.set_title(clean(doc_title) or "Recipe")
    pdf.set_creator("Recipe Chef")
    pdf.add_font("Noto", "", FONT_DIR / "NotoSans-Regular.ttf")
    pdf.add_font("Noto", "B", FONT_DIR / "NotoSans-Bold.ttf")
    fallbacks = []
    if _DEVANAGARI.search(text):
        pdf.add_font("NotoDeva", "", FONT_DIR / "NotoSansDevanagari-Regular.ttf")
        pdf.add_font("NotoDeva", "B", FONT_DIR / "NotoSansDevanagari-Bold.ttf")
        fallbacks.append("NotoDeva")
    if _CJK.search(text):   # the Japanese font is big, so it's only loaded when needed
        pdf.add_font("NotoJP", "", FONT_DIR / "NotoSansJP-Regular.ttf")
        pdf.add_font("NotoJP", "B", FONT_DIR / "NotoSansJP-Bold.ttf")
        fallbacks.append("NotoJP")
    if fallbacks:
        pdf.set_fallback_fonts(fallbacks, exact_match=False)
    pdf.set_text_shaping(True)
    pdf.set_margins(18, 14, 18)
    pdf.set_auto_page_break(auto=True, margin=18)
    W = pdf.w - pdf.l_margin - pdf.r_margin

    def room(h):
        """Start a new page unless h mm still fit."""
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()

    def height(txt, w, lh, size, style=""):
        pdf.set_font("Noto", style, size)
        return pdf.multi_cell(w, lh, txt, dry_run=True, output="HEIGHT")

    def heading(label):
        pdf.ln(4)
        room(22)
        y = pdf.get_y()
        pdf.set_fill_color(*BRAND)
        pdf.rect(pdf.l_margin, y + 1.2, 1.2, 4.6, style="F")
        pdf.set_xy(pdf.l_margin + 3.5, y)
        pdf.set_font("Noto", "B", 12.5)
        pdf.set_text_color(*INK)
        pdf.multi_cell(W - 3.5, 7, label, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1.5)

    def paragraph(t, size=10, color=BODY, lh=5.4):
        room(height(t, W, lh, size))
        pdf.set_font("Noto", "", size)
        pdf.set_text_color(*color)
        pdf.multi_cell(W, lh, t, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1.5)

    def meta_boxes(meta):
        n = len(meta)
        gap = 2.5
        bw = (W - gap * (n - 1)) / n
        room(16)
        y = pdf.get_y()
        for i, (k, v) in enumerate(meta):
            x = pdf.l_margin + i * (bw + gap)
            pdf.set_fill_color(*SOFT)
            pdf.set_draw_color(*LINE)
            pdf.set_line_width(0.25)
            pdf.rect(x, y, bw, 13.5, style="DF", round_corners=True, corner_radius=2)
            pdf.set_xy(x + 3, y + 2)
            size = 10.5 if n <= 4 else 9.5
            pdf.set_font("Noto", "B", size)
            while size > 7 and pdf.get_string_width(v) > bw - 6:   # long values ("4 of 5 matched") shrink to fit
                size -= 0.5
                pdf.set_font("Noto", "B", size)
            while v and pdf.get_string_width(v) > bw - 6:
                v = v[:-2].rstrip() + "…"
            pdf.set_text_color(*INK)
            pdf.cell(bw - 6, 5.2, v)
            pdf.set_xy(x + 3, y + 7.4)
            pdf.set_font("Noto", "", 7.8)
            pdf.set_text_color(*MUTED)
            pdf.cell(bw - 6, 4, k)
        pdf.set_xy(pdf.l_margin, y + 13.5 + 4)

    def ingredients(block):
        pantry = block["pantry"]
        cols = (24, 46, 30) if not pantry else (14, 22, 39, 25)
        heads = (_t("Qty"), _t("Ingredient"), _t("Prep"))
        heads = heads if not pantry else ("", *heads)
        pdf.set_font("Noto", "", 9.5)
        pdf.set_draw_color(*LINE)
        pdf.set_line_width(0.25)
        with pdf.table(col_widths=cols, width=W, text_align="LEFT", line_height=5.6, padding=(1.8, 2.2),
                       borders_layout="HORIZONTAL_LINES",
                       headings_style=FontFace(emphasis="BOLD", color=BRAND, fill_color=BRAND_SOFT),
                       first_row_as_headings=True) as table:
            table.row(heads)
            for n, r in enumerate(block["rows"]):
                fill = SOFT if n % 2 else (255, 255, 255)   # zebra rows
                row = table.row()
                if pantry:
                    row.cell(_t("Buy") if r["missing"] else _t("Have"), style=FontFace(
                        emphasis="BOLD", color=BRAND if r["missing"] else (21, 128, 61), fill_color=fill))
                row.cell(r["qty"], style=FontFace(emphasis="BOLD", color=INK, fill_color=fill))
                row.cell(r["name"], style=FontFace(color=INK, fill_color=fill))
                row.cell(r["prep"], style=FontFace(color=MUTED, fill_color=fill))
        pdf.ln(3)

    def steps(items):
        for i, s in enumerate(items, 1):
            h = max(height(s, W - 10, 5.4, 10), 6)
            room(h + 2)
            y = pdf.get_y()
            pdf.set_fill_color(*BRAND)
            pdf.ellipse(pdf.l_margin, y + 0.3, 6, 6, style="F")
            pdf.set_xy(pdf.l_margin, y + 0.3)
            pdf.set_font("Noto", "B", 8.5)
            pdf.set_text_color(255, 255, 255)
            pdf.cell(6, 6, str(i), align="C")
            pdf.set_xy(pdf.l_margin + 10, y)
            pdf.set_font("Noto", "", 10)
            pdf.set_text_color(*BODY)
            pdf.multi_cell(W - 10, 5.4, s, new_x="LMARGIN", new_y="NEXT")
            pdf.set_y(max(pdf.get_y(), y + 6.6) + 2)

    def bullets(items):
        for s in items:
            h = height(s, W - 6, 5.3, 10)
            room(h + 1)
            y = pdf.get_y()
            pdf.set_fill_color(*BRAND)
            pdf.ellipse(pdf.l_margin + 0.8, y + 2.05, 1.6, 1.6, style="F")
            pdf.set_xy(pdf.l_margin + 6, y)
            pdf.set_font("Noto", "", 10)
            pdf.set_text_color(*BODY)
            pdf.multi_cell(W - 6, 5.3, s, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1.2)

    def nutrition(items):
        per_row = 4
        rows = [items[i:i + per_row] for i in range(0, len(items), per_row)]
        gap = 2.5
        bw = (W - gap * (per_row - 1)) / per_row
        for row in rows:
            room(17)
            y = pdf.get_y()
            for i, (label, value, dv) in enumerate(row):
                x = pdf.l_margin + i * (bw + gap)
                pdf.set_fill_color(*SOFT)
                pdf.set_draw_color(*LINE)
                pdf.rect(x, y, bw, 15, style="DF", round_corners=True, corner_radius=2)
                pdf.set_xy(x + 3, y + 1.8)
                pdf.set_font("Noto", "", 7.8)
                pdf.set_text_color(*MUTED)
                pdf.cell(bw - 6, 4, label)
                pdf.set_xy(x + 3, y + 5.6)
                pdf.set_font("Noto", "B", 11)
                pdf.set_text_color(*INK)
                pdf.cell(bw - 6, 5.5, value)
                if dv:
                    pdf.set_xy(x + 3, y + 10.6)
                    pdf.set_font("Noto", "", 7.2)
                    pdf.set_text_color(*MUTED)
                    pdf.cell(bw - 6, 3.6, dv)
            pdf.set_xy(pdf.l_margin, y + 15 + gap)
        pdf.set_font("Noto", "", 7.5)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(W, 4, _t("Per serving. AI estimate, not medical advice."), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

    def generic_table(block):
        head, rows = block["head"], block["rows"]
        ncols = max(len(head), *(len(r) for r in rows))
        pdf.set_font("Noto", "", 9)
        pdf.set_draw_color(*LINE)
        with pdf.table(width=W, text_align="LEFT", line_height=5.2, padding=(1.6, 2),
                       borders_layout="HORIZONTAL_LINES",
                       headings_style=FontFace(emphasis="BOLD", color=BRAND, fill_color=BRAND_SOFT),
                       first_row_as_headings=bool(head)) as table:
            if head:
                table.row(head + [""] * (ncols - len(head)))
            for n, r in enumerate(rows):
                style = FontFace(color=BODY, fill_color=SOFT if n % 2 else (255, 255, 255))
                row = table.row()
                for v in r + [""] * (ncols - len(r)):
                    row.cell(v, style=style)
        pdf.ln(3)

    def allergen_box(names):
        t = _t("Contains: {items}", items=", ".join(_t(n) for n in names))
        h = height(t, W - 8, 5, 9.5, "B") + 5
        room(h + 2)
        y = pdf.get_y()
        pdf.set_fill_color(*AMBER_SOFT)
        pdf.set_draw_color(*AMBER_LINE)
        pdf.rect(pdf.l_margin, y, W, h, style="DF", round_corners=True, corner_radius=2)
        pdf.set_xy(pdf.l_margin + 4, y + 2.5)
        pdf.set_font("Noto", "B", 9.5)
        pdf.set_text_color(*AMBER_INK)
        pdf.multi_cell(W - 8, 5, t, new_x="LMARGIN", new_y="NEXT")
        pdf.set_y(y + h + 3)

    def credit():
        """Closing card: who made this and where to get more."""
        pdf.ln(5)
        room(22)
        y = pdf.get_y()
        h = 17
        pdf.set_fill_color(*BRAND_SOFT)
        pdf.set_draw_color(*BRAND_SOFT)
        pdf.rect(pdf.l_margin, y, W, h, style="DF", round_corners=True, corner_radius=2.5)
        pdf.set_xy(pdf.l_margin + 5, y + 3)
        pdf.set_font("Noto", "B", 10.5)
        pdf.set_text_color(*BRAND)
        pdf.cell(W - 10, 5.5, _t("Recipe by Recipe Chef"), link=site_url or "")
        pdf.set_xy(pdf.l_margin + 5, y + 9)
        pdf.set_font("Noto", "", 8.8)
        pdf.set_text_color(*BODY)
        lead = _t("Your AI cooking assistant. Find more recipes, meal plans and shopping lists at") + " " if site_display \
            else _t("Your AI cooking assistant for recipes, meal plans and shopping lists.")
        if site_display:   # a long domain later: keep the line from running off the card
            pdf.set_font("Noto", "B", 8.8)
            url_w = pdf.get_string_width(site_display)
            pdf.set_font("Noto", "", 8.8)
            if pdf.get_string_width(lead) + url_w > W - 12:
                lead = _t("Find more recipes at") + " "
        pdf.cell(pdf.get_string_width(lead) + 0.3, 5, lead)
        if site_display:
            pdf.set_font("Noto", "B", 8.8)
            pdf.set_text_color(*BRAND)
            pdf.cell(W - 10 - pdf.get_string_width(lead), 5, site_display, link=site_url)
        pdf.set_y(y + h + 2)

    for r in recipes:
        pdf.add_page()
        if r["country"]:
            pdf.set_font("Noto", "", 9)
            pdf.set_text_color(*MUTED)
            pdf.cell(0, 5, r["country"], new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Noto", "B", 21)
        pdf.set_text_color(*INK)
        pdf.multi_cell(W, 9.5, r["title"], new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2.5)
        for p in r["intro"]:
            paragraph(p, size=10.5, color=BODY, lh=5.8)
        if r["meta"]:
            meta_boxes(r["meta"][:6])
        if r["source"]:
            paragraph(r["source"], size=8.5, color=MUTED, lh=4.5)
        if r["allergens"]:
            allergen_box(r["allergens"])
        for s in r["sections"]:
            if not s["blocks"]:
                continue
            if s["heading"]:
                heading(s["heading"])
            for b in s["blocks"]:
                kind = b["type"]
                if kind == "ingredients":
                    ingredients(b)
                elif kind == "steps":
                    steps(b["items"])
                elif kind == "list":
                    bullets(b["items"])
                elif kind == "nutrition":
                    nutrition(b["items"])
                elif kind == "table":
                    generic_table(b)
                elif kind == "note":
                    for p in b["paras"]:
                        paragraph(p, size=10, color=AMBER_INK)
                else:
                    for p in b["paras"]:
                        paragraph(p)
        credit()
    return bytes(pdf.output())
