"""Pantry helpers: turn shopping-list lines into plain ingredient names."""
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


def pantry_name(text: str) -> str:
    """"500 g chicken thighs" → "chicken thighs", "2 cans of chickpeas" → "chickpeas", "Salt" → "Salt"."""
    name = " ".join(str(text or "").split())
    stripped = _TRAILING_COUNT_RE.sub("", name)          # "eggs (12)" → "eggs"
    for _ in range(2):                                    # "2 x 400g tins tomatoes" needs two passes
        stripped = _QUANTITY_RE.sub("", stripped, count=1).strip(" ,-–")
    stripped = _LEADING_CONTAINER_RE.sub("", stripped)   # "tins tomatoes" → "tomatoes"
    return (stripped or name)[:120]
