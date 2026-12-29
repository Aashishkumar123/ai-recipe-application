"""Use-by dates for pantry items: rough shelf-life estimates for perishables, and the
"use soon" window the Pantry tab, reminders and the digest share.

Estimates are deliberately cautious (fridge storage, opened or fresh from the shop) and are
shown with a "~" so people know to check and correct them.
"""
import re
from datetime import date, timedelta

from django.utils import timezone

USE_SOON_DAYS = 2           # expired, today, tomorrow or the day after → "Use soon"

# Days by aisle for things that go off; shelf-stable aisles get no estimate
AISLE_DAYS = {"meat": 2, "produce": 5, "dairy": 7, "bakery": 4}

# More specific estimates, checked first (longest match wins)
ITEM_DAYS = {
    # meat & fish
    "fish": 1, "salmon": 1, "cod": 1, "prawn": 1, "shrimp": 1, "mussel": 1, "squid": 1, "scallop": 1,
    "mince": 1, "minced meat": 1, "minced beef": 1, "minced pork": 1, "minced lamb": 1, "minced chicken": 1,
    "minced turkey": 1, "ground beef": 1, "ground pork": 1, "ground turkey": 1,
    "sausage": 3, "bacon": 7, "ham": 5, "chorizo": 21, "salami": 21, "smoked salmon": 5,
    # dairy & eggs
    "milk": 6, "cream": 5, "yogurt": 10, "yoghurt": 10, "egg": 21, "butter": 30, "cheese": 21,
    "cheddar": 28, "parmesan": 60, "mozzarella": 5, "ricotta": 5, "feta": 7, "paneer": 5, "tofu": 4,
    "cream cheese": 10, "sour cream": 10, "creme fraiche": 10, "crème fraîche": 10,
    # produce
    "berries": 3, "strawberry": 3, "raspberry": 2, "blueberry": 5, "spinach": 4, "lettuce": 5,
    "salad leaves": 3, "rocket": 3, "arugula": 3, "herbs": 5, "basil": 4, "coriander": 5, "cilantro": 5,
    "parsley": 7, "mint": 5, "mushroom": 5, "avocado": 4, "banana": 5, "tomato": 7, "cucumber": 7,
    "courgette": 7, "zucchini": 7, "bell pepper": 7, "red pepper": 7, "green pepper": 7, "yellow pepper": 7,
    "broccoli": 5, "cauliflower": 7, "asparagus": 3,
    "green bean": 5, "bean sprout": 2, "spring onion": 7, "scallion": 7, "lemon": 21, "lime": 21,
    "orange": 21, "apple": 30, "pear": 7, "grape": 7, "carrot": 21, "cabbage": 21, "celery": 14,
    "potato": 21, "sweet potato": 21, "onion": 30, "shallot": 30, "garlic": 30, "ginger": 21,
    "pumpkin": 30, "squash": 30, "beetroot": 14, "leek": 10, "kale": 5, "corn on the cob": 3,
    # bakery
    "bread": 4, "sourdough": 4, "baguette": 2, "croissant": 2, "tortilla": 14, "pita": 5, "naan": 4,
}

def _pattern(kw: str) -> re.Pattern:
    # Simple plurals: tomato → tomatoes, strawberry → strawberries
    if kw.endswith("y") and not kw.endswith(("ay", "ey", "oy", "uy")):
        return re.compile(r"\b" + re.escape(kw[:-1]) + r"(?:y|ies)\b")
    return re.compile(r"\b" + re.escape(kw) + r"(?:e?s)?\b")


_PATTERNS = sorted(((kw, _pattern(kw)) for kw in ITEM_DAYS), key=lambda p: -len(p[0]))
# Words that make an item keep much longer, whatever it is ("frozen peas", "tinned tomatoes")
_KEEPS = re.compile(r"\b(frozen|tinned|canned|dried|jar|jarred|powder|flakes|uht|long[- ]life|pickled|paste|sauce"
                    r"|ice cream|peanut butter|nut butter|coconut milk|condensed milk|evaporated milk)\b")


def estimated_days(name: str, aisle: str = "") -> int | None:
    """Typical days until a just-bought item should be used, or None for shelf-stable things."""
    text = " ".join(str(name).lower().split())
    if _KEEPS.search(text):
        return None
    for kw, pattern in _PATTERNS:
        if pattern.search(text):
            return ITEM_DAYS[kw]
    return AISLE_DAYS.get(aisle)


def estimated_date(name: str, aisle: str = "", today: date | None = None) -> date | None:
    days = estimated_days(name, aisle)
    return (today or timezone.localdate()) + timedelta(days=days) if days is not None else None


def days_left(expires_on: date | None, today: date | None = None) -> int | None:
    return None if expires_on is None else (expires_on - (today or timezone.localdate())).days


def use_soon(expires_on: date | None, today: date | None = None) -> bool:
    left = days_left(expires_on, today)
    return left is not None and left <= USE_SOON_DAYS


def when_text(expires_on: date, today: date | None = None) -> str:
    """"expired", "today", "tomorrow", "in 3 days" — for reminders."""
    from ui.i18n import gettext as _t   # in the active language (notifications run in the user's)

    left = days_left(expires_on, today)
    if left < 0:
        return _t("expired")
    return {0: _t("today"), 1: _t("tomorrow")}.get(left) or _t("in {n} days", n=left)
