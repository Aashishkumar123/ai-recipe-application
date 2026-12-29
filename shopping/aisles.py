"""Store aisles for shopping list items, and a keyword classifier for the common cases.

Items the keywords can't place are left unclassified ("") and sorted later by one batched
LLM call (see services.classify_aisles) when the user switches a list to aisle view.
"""
import re

# Store order. key → (label, emoji)
AISLES = {
    "produce":   ("Produce", "🥬"),
    "meat":      ("Meat & Fish", "🥩"),
    "dairy":     ("Dairy & Eggs", "🧀"),
    "bakery":    ("Bakery", "🍞"),
    "pantry":    ("Pantry", "🥫"),
    "spices":    ("Spices & Condiments", "🧂"),
    "frozen":    ("Frozen", "🧊"),
    "drinks":    ("Drinks", "🥤"),
    "household": ("Household", "🧻"),
    "other":     ("Other", "📦"),
}

KEYWORDS = {
    "produce": [
        "apple", "apricot", "avocado", "banana", "basil", "bean sprout", "beetroot", "beet", "bell pepper",
        "berries", "blackberry", "blueberry", "bok choy", "broccoli", "brussels sprout", "cabbage", "capsicum",
        "carrot", "cauliflower", "celery", "chard", "cherry", "cherry tomato", "chilli", "chili", "chive",
        "cilantro", "clementine", "coriander", "corn on the cob", "courgette", "cucumber", "dill", "eggplant",
        "aubergine", "fennel", "fig", "garlic", "ginger", "grape", "grapefruit", "green bean", "green onion",
        "herbs", "jalapeno", "jalapeño", "kale", "kiwi", "leek", "lemon", "lemongrass", "lettuce", "lime",
        "mango", "melon", "mint", "mushroom", "nectarine", "okra", "onion", "orange", "parsley", "parsnip",
        "pea", "peach", "pear", "pineapple", "plum", "pomegranate", "potato", "pumpkin", "radish", "raspberry",
        "rocket", "arugula", "rosemary", "salad leaves", "scallion", "shallot", "snow pea", "spinach",
        "spring onion", "squash", "strawberry", "sweet potato", "sweetcorn", "thyme", "tomato", "turnip",
        "watermelon", "zucchini", "fresh herbs", "sage", "spring greens", "microgreens",
        "red pepper", "green pepper", "yellow pepper", "lemon juice", "lime juice", "lemon zest", "lime zest",
    ],
    "meat": [
        "anchovy", "bacon", "beef", "chicken", "chorizo", "cod", "crab", "duck", "fish", "guanciale", "ham",
        "lamb", "lobster", "mince", "minced meat", "mussel", "pancetta", "pork", "prawn", "prosciutto",
        "salami", "salmon", "sausage", "scallop", "sea bass", "shrimp", "squid", "steak", "trout", "tuna steak",
        "turkey", "veal", "venison", "mackerel", "sardine", "tilapia", "haddock", "halibut", "clams", "oyster",
        "chicken breast", "chicken thigh", "ground beef", "ground pork", "ground turkey", "meatball",
    ],
    "dairy": [
        "butter", "buttermilk", "cheddar", "cheese", "cottage cheese", "cream", "cream cheese", "creme fraiche",
        "crème fraîche", "double cream", "egg", "feta", "ghee", "gouda", "greek yogurt", "gruyere", "halloumi",
        "heavy cream", "kefir", "mascarpone", "milk", "mozzarella", "paneer", "parmesan", "pecorino",
        "ricotta", "single cream", "sour cream", "whipping cream", "yogurt", "yoghurt", "curd", "tofu",
        "oat milk", "almond milk", "soy milk", "plant milk", "brie", "goat cheese",
    ],
    "bakery": [
        "bagel", "baguette", "bread", "brioche", "bun", "ciabatta", "croissant", "english muffin", "flatbread",
        "focaccia", "naan", "pita", "roll", "sourdough", "tortilla", "wrap", "pizza base", "taco shell",
        "breadcrumbs", "panko",
    ],
    "pantry": [
        "almond", "baking powder", "baking soda", "barley", "beans", "black beans", "broth", "bulgur",
        "cannellini", "cashew", "cereal", "chickpea", "chocolate", "cocoa", "coconut milk", "coconut cream",
        "cornflour", "cornstarch", "couscous", "crackers", "dates", "flour", "granola", "honey", "jam",
        "kidney beans", "lentil", "maple syrup", "noodle", "nuts", "oats", "oil", "olive oil", "olives",
        "pasta", "peanut", "peanut butter", "pecan", "pine nut", "polenta", "quinoa", "raisin", "rice",
        "rice noodle", "sesame seed", "spaghetti", "penne", "fusilli", "linguine", "lasagne", "macaroni",
        "stock", "stock cube", "chicken stock", "beef stock", "vegetable stock", "chicken broth",
        "sugar", "brown sugar", "icing sugar", "sunflower seed", "tahini", "tinned tomato", "canned tomato",
        "chopped tomatoes", "tomato paste", "tomato puree", "passata", "tomato sauce", "tuna", "vanilla",
        "vinegar", "walnut", "yeast", "pistachio", "hazelnut", "chia seed", "flaxseed", "dried fruit",
        "gelatin", "custard powder", "evaporated milk", "condensed milk", "ramen", "udon", "soba",
    ],
    "spices": [
        "allspice", "bay leaf", "bay leaves", "black pepper", "cardamom", "cayenne", "chilli flakes",
        "chili flakes", "chili powder", "chilli powder", "cinnamon", "clove", "coriander seed", "cumin",
        "curry paste", "curry powder", "fennel seed", "fish sauce", "five spice", "garam masala",
        "garlic powder", "harissa", "hot sauce", "ketchup", "mayonnaise", "mayo", "mirin", "miso", "mustard",
        "nutmeg", "onion powder", "oregano", "oyster sauce", "paprika", "peppercorn", "pesto", "salt",
        "saffron", "smoked paprika", "soy sauce", "sriracha", "star anise", "sumac", "tamari", "turmeric",
        "worcestershire", "za'atar", "zaatar", "chaat masala", "asafoetida", "hing", "fenugreek",
        "mustard seed", "dried oregano", "dried thyme", "italian seasoning", "seasoning", "bbq sauce",
        "teriyaki", "gochujang", "sambal", "chipotle", "white pepper", "pepper",
        "ground coriander", "ground cumin", "ground ginger", "ground cinnamon", "ground turmeric",
        "ground cloves", "ground nutmeg", "ground cardamom",
    ],
    "frozen": [
        "frozen", "ice cream", "frozen peas", "frozen berries", "ice", "sorbet", "fish fingers",
    ],
    "drinks": [
        "beer", "coffee", "cola", "juice", "lemonade", "soda", "sparkling water", "tea", "tonic", "wine",
        "orange juice", "kombucha", "mineral water", "red wine", "white wine", "sake", "rum", "vodka",
    ],
    "household": [
        "aluminium foil", "aluminum foil", "baking paper", "bin bags", "cling film", "dish soap",
        "detergent", "foil", "kitchen roll", "paper towel", "parchment", "sponge", "tissues",
        "toilet paper", "washing up liquid", "zip bags", "napkins",
    ],
}

# Words that decide the aisle on their own, whatever the ingredient ("frozen spinach" → frozen)
MODIFIERS = [
    (re.compile(r"\bfrozen\b"), "frozen"),
    (re.compile(r"\b(canned|tinned|can of|cans of|tin of|tins of|jar of|jarred)\b"), "pantry"),
]

def _keyword_pattern(kw: str) -> re.Pattern:
    # Allow simple plurals: tomato→tomatoes, egg→eggs, cherry→cherries
    if kw.endswith("y") and not kw.endswith(("ay", "ey", "oy", "uy")):
        stem = re.escape(kw[:-1]) + r"(?:y|ies)"
    else:
        stem = re.escape(kw) + r"(?:e?s)?"
    return re.compile(r"\b" + stem + r"\b")


_PATTERNS = [(aisle, kw, _keyword_pattern(kw)) for aisle, words in KEYWORDS.items() for kw in words]


def classify(text: str) -> str:
    """Best aisle for an item by keyword, or "" when nothing matches (left for the LLM)."""
    t = " ".join(str(text).lower().split())
    for pattern, aisle in MODIFIERS:
        if pattern.search(t):
            return aisle
    best = None
    for aisle, kw, pattern in _PATTERNS:
        if pattern.search(t) and (best is None or len(kw) > len(best[1])):
            best = (aisle, kw)
    # Longest keyword wins: "coconut milk" (pantry) beats "milk", "bell pepper" (produce) beats "pepper"
    return best[0] if best else ""


def aisle_options() -> list[dict]:
    from ui.i18n import gettext as _t
    return [{"key": k, "label": _t(label), "emoji": emoji} for k, (label, emoji) in AISLES.items()]
