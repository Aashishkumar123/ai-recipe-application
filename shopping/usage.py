"""Cooking a recipe uses up pantry items: match the recipe's ingredients to pantry items and work out
what's left ("eggs 6 → 2", "milk 1 litre → 800 ml").

Nothing here changes the pantry. The preview goes to the user to confirm or adjust first, because
matching names and converting amounts can never be perfect.
"""
import re
from fractions import Fraction

# Words that don't change which ingredient it is
_FILLER = {
    "fresh", "large", "medium", "small", "big", "whole", "chopped", "diced", "sliced", "minced", "grated",
    "finely", "roughly", "boneless", "skinless", "ripe", "extra", "virgin", "organic", "free", "range",
    "of", "and", "or", "a", "the", "to", "taste", "for", "serving", "optional", "plain", "unsalted", "salted",
    "raw", "cooked", "dried", "ground", "peeled", "crushed", "softened", "melted", "cold", "warm", "room",
    "temperature", "about", "some", "few", "x",
}
# Words that make a different ingredient: "coconut milk" isn't milk, "sweet potato" isn't potato
_COMPOUND = {
    "coconut", "almond", "oat", "soy", "soya", "peanut", "cashew", "sweet", "spring", "sesame", "rice", "corn",
    "brown", "icing", "caster", "powdered", "condensed", "evaporated", "cream", "sour", "stock", "broth",
    "powder", "paste", "sauce", "flakes", "juice", "zest", "vinegar", "oil", "butter", "flour", "syrup",
}

_UNICODE_FRACTIONS = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}

# unit → (dimension, size in the dimension's base unit)
_UNITS = {
    "g": ("mass", 1), "gram": ("mass", 1), "kg": ("mass", 1000), "kilogram": ("mass", 1000), "mg": ("mass", 0.001),
    "oz": ("mass", 28.35), "ounce": ("mass", 28.35), "lb": ("mass", 453.6), "lbs": ("mass", 453.6), "pound": ("mass", 453.6),
    "ml": ("volume", 1), "millilitre": ("volume", 1), "milliliter": ("volume", 1), "cl": ("volume", 10),
    "dl": ("volume", 100), "l": ("volume", 1000), "litre": ("volume", 1000), "liter": ("volume", 1000),
    "tsp": ("volume", 5), "teaspoon": ("volume", 5), "tbsp": ("volume", 15), "tablespoon": ("volume", 15),
    "cup": ("volume", 240), "fl oz": ("volume", 29.57),
    "": ("count", 1), "large": ("count", 1), "medium": ("count", 1), "small": ("count", 1), "whole": ("count", 1),
    "piece": ("count", 1), "pc": ("count", 1), "pcs": ("count", 1),
}
_BIG_TO_SMALL = {"kg": "g", "kilogram": "g", "l": "ml", "litre": "ml", "liter": "ml"}
USED_UP_SHARE = 0.02   # less than 2% left counts as used up

_AMOUNT_RE = re.compile(
    r"^\s*(?P<amount>\d+\s+\d+/\d+|\d+/\d+|\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(?P<upper>\d+(?:[.,]\d+)?))?\s*(?P<unit>.*?)\s*$"
)


def _singular(word: str) -> str:
    if len(word) <= 3 or word.endswith("ss"):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("oes", "ches", "shes", "xes", "ses")):
        return word[:-2]
    return word[:-1] if word.endswith("s") else word


def tokens(name: str) -> set[str]:
    words = re.findall(r"[a-zà-ÿ]+", re.sub(r"\(.*?\)", " ", name.lower()))
    return {_singular(w) for w in words if w not in _FILLER}


def match_score(ingredient: set[str], pantry: set[str]) -> int:
    """How well a pantry item's name matches an ingredient's (0 = not the same thing).

    One name's words must contain the other's, and the extra words mustn't turn it into a different
    ingredient: "chicken" ↔ "chicken thighs" and "lemon juice" ↔ "lemons" match;
    "coconut milk" ↔ "milk" and "chicken stock" ↔ "chicken thighs" don't.
    """
    if not ingredient or not pantry:
        return 0
    if pantry <= ingredient:
        extra = ingredient - pantry
        if extra & _COMPOUND and not extra <= {"juice", "zest"}:   # juice / zest of a lemon still uses the lemon
            return 0
    elif ingredient <= pantry:
        if (pantry - ingredient) & _COMPOUND:
            return 0
    else:
        return 0
    return len(ingredient & pantry) * 10 - len(ingredient ^ pantry)


# ── Amounts ───────────────────────────────────────────────────

def parse_amount(text: str) -> tuple[float, str] | None:
    """"1 1/2 cups" → (1.5, "cup"), "400 g" → (400, "g"), "2-3" → (3, ""), "to taste" → None."""
    text = str(text or "").strip().lower()
    for char, frac in _UNICODE_FRACTIONS.items():
        text = re.sub(rf"(\d)\s*{char}", rf"\1 {frac}", text).replace(char, frac)
    m = _AMOUNT_RE.match(text)
    if not m:
        return None
    raw = m.group("upper") or m.group("amount")
    try:
        amount = float(sum(Fraction(part.replace(",", ".")) for part in raw.split()))
    except (ValueError, ZeroDivisionError):
        return None
    unit = re.sub(r"[.]", "", m.group("unit")).strip()
    unit = unit if unit in _UNITS else _singular(unit)
    return amount, unit


def _dimension(unit: str) -> tuple[str, float]:
    # Units we don't convert (cans, bunches, cloves…) only match themselves
    return _UNITS.get(unit, (f"unit:{unit}", 1))


def _fmt(number: float) -> str:
    if number >= 10:
        return str(round(number))
    rounded = round(number, 1)
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"


def remaining(current: str, used: list[str]) -> tuple[str | None, bool]:
    """(what's left in the pantry's own unit, used up?) — (None, False) when it can't be worked out."""
    have = parse_amount(current)
    if not have or not used:
        return None, False
    have_amount, have_unit = have
    dim, size = _dimension(have_unit)
    total_used = 0.0
    for text in used:
        use = parse_amount(text)
        if not use:
            return None, False
        use_dim, use_size = _dimension(use[1])
        if use_dim != dim:
            return None, False
        total_used += use[0] * use_size
    have_base = have_amount * size
    left = have_base - total_used
    if left <= have_base * USED_UP_SHARE:
        return "", True
    unit_word = re.sub(r"^[\d\s/.,–-]+", "", current.strip())   # keep the pantry's own spelling ("litre", "cans")
    value = left / size
    if value < 1 and have_unit in _BIG_TO_SMALL:               # 0.8 litre → 800 ml
        small = _BIG_TO_SMALL[have_unit]
        return f"{_fmt(left / _UNITS[small][1])} {small}", False
    if _fmt(value) == "1" and unit_word.endswith("s") and len(unit_word) > 3:
        unit_word = unit_word[:-1]                              # "1 cans" → "1 can"
    return f"{_fmt(value)} {unit_word}".strip(), False


def preview(pantry_items, ingredients: list[dict]) -> dict:
    """Which pantry items the recipe uses and what's left of each.

    ingredients: [{"qty": "2 large", "name": "eggs"}] as shown on the card (already scaled).
    Returns {"matches": [...], "unmatched": n}; each match:
    {id, name, current, used: [...], remaining, action: "set" | "remove" | "none", confident}.
    """
    items = [(p, tokens(p.name)) for p in pantry_items]
    found: dict[int, dict] = {}
    unmatched = 0
    for ing in ingredients:
        name, qty = str(ing.get("name") or "").strip(), str(ing.get("qty") or "").strip()
        ing_tokens = tokens(name)
        scored = [(match_score(ing_tokens, toks), p) for p, toks in items]
        score, best = max(scored, key=lambda s: s[0], default=(0, None))
        if not score:
            unmatched += 1
            continue
        entry = found.setdefault(best.id, {"item": best, "used": [], "ingredients": []})
        entry["ingredients"].append(f"{qty} {name}".strip())
        if qty:
            # "1 egg" (of an egg yolk) is a count of the pantry item itself
            parsed = parse_amount(qty)
            if parsed and parsed[1] and _singular(parsed[1]) in ing_tokens | tokens(best.name):
                qty = _fmt(parsed[0])
            entry["used"].append(qty)

    matches = []
    for entry in found.values():
        item = entry["item"]
        left, used_up = remaining(item.quantity, entry["used"]) if item.quantity else (None, False)
        if used_up:
            action, confident = "remove", True
        elif left is not None:
            action, confident = "set", True
        else:
            action, confident = "none", False
        matches.append({
            "id": item.id, "name": item.name, "current": item.quantity, "used": entry["ingredients"],
            "remaining": left if left is not None else item.quantity, "action": action, "confident": confident,
        })
    matches.sort(key=lambda m: (not m["confident"], m["name"].lower()))
    return {"matches": matches, "unmatched": unmatched}
