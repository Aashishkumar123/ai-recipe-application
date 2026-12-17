"""Pantry helpers: split shopping-list lines into a quantity and a plain ingredient name."""
import re

# Leading amount: "2", "1/2", "1 1/2", "1½", "0.5", "2-3", "½"
_AMOUNT = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+\s*[¼½¾⅓⅔⅛⅜⅝⅞]|\d*[.,]?\d+|[¼½¾⅓⅔⅛⅜⅝⅞])(?:\s*[-–]\s*(?:\d*[.,]?\d+))?"
_UNITS = (
    r"(?:kg|g|grams?|mg|l|litres?|liters?|ml|cl|dl|oz|ounces?|lbs?|pounds?|cups?|tbsps?|tablespoons?|tsps?|teaspoons?|"
    r"cloves?|bunch(?:es)?|cans?|tins?|jars?|packs?|packets?|bottles?|bags?|boxes?|pieces?|pcs|slices?|sprigs?|"
    r"handfuls?|pinch(?:es)?|dash(?:es)?|stalks?|heads?|fillets?|large|medium|small)"
)
_QUANTITY_RE = re.compile(rf"^\s*(?:{_AMOUNT})\s*(?:x\s*)?(?:{_UNITS}\b\.?)?\s*(?:of\s+)?", re.IGNORECASE)
_TRAILING_COUNT_RE = re.compile(r"\s*\(\s*\d[^)]*\)\s*$")
# "jar of honey", "tins tomatoes" — but not "can opener"
_LEADING_CONTAINER_RE = re.compile(
    r"^(?:(?:cans?|tins?|jars?|packs?|packets?|bottles?|bags?|box(?:es)?)\s+of\s+|(?:cans|tins|jars|packs|packets|bottles|bags|boxes)\s+)",
    re.IGNORECASE,
)


MAX_QUANTITY = 40


def split_quantity(text: str) -> tuple[str, str]:
    """"500 g chicken thighs" → ("500 g", "chicken thighs"), "2 cans of chickpeas" → ("2 cans", "chickpeas"),
    "eggs (12)" → ("12", "eggs"), "Salt" → ("", "Salt")."""
    name = " ".join(str(text or "").split())
    rest, parts = name, []
    trailing = _TRAILING_COUNT_RE.search(rest)                # "eggs (12)" → "eggs"
    if trailing:
        rest = rest[:trailing.start()]
    for _ in range(2):                                        # "2 x 400g tins tomatoes" needs two passes
        match = _QUANTITY_RE.match(rest)
        if not match or not match.group(0).strip():
            break
        parts.append(match.group(0))
        rest = rest[match.end():].strip(" ,-–")
    container = _LEADING_CONTAINER_RE.match(rest)             # "tins tomatoes" → "tomatoes"
    if container:
        parts.append(container.group(0))
        rest = rest[container.end():]
    if not rest.strip():                                      # nothing left: it was all name ("Can opener" etc.)
        return "", name[:120]
    quantity = re.sub(r"\s+of$", "", " ".join(" ".join(parts).split()), flags=re.IGNORECASE).strip(" ,-–x")
    if trailing and not quantity:
        quantity = trailing.group(0).strip(" ()")
    return quantity[:MAX_QUANTITY], rest.strip()[:120]


def pantry_name(text: str) -> str:
    """"500 g chicken thighs" → "chicken thighs", "2 cans of chickpeas" → "chickpeas", "Salt" → "Salt"."""
    return split_quantity(text)[1]


_SIMPLE_QTY_RE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([^\d\s].*)?$")


def _unit_key(unit: str) -> str:
    unit = unit.lower().strip(" .")
    return unit[:-1] if unit.endswith("s") and len(unit) > 2 else unit   # "cans" = "can", but not "g"


def add_quantities(current: str, extra: str) -> str | None:
    """"6" + "6" → "12", "500 g" + "250g" → "750 g", "1 can" + "2 cans" → "3 can"; None when they can't be added."""
    a, b = _SIMPLE_QTY_RE.match(current.strip()), _SIMPLE_QTY_RE.match(extra.strip())
    if not a or not b or _unit_key(a.group(2) or "") != _unit_key(b.group(2) or ""):
        return None
    total = float(a.group(1).replace(",", ".")) + float(b.group(1).replace(",", "."))
    number = str(int(total)) if total.is_integer() else f"{total:g}"
    units = sorted({(a.group(2) or "").strip(), (b.group(2) or "").strip()}, key=len)
    unit = units[-1] if total > 1 else units[0]   # "3 cans", "1 can"
    return f"{number} {unit}".strip()
