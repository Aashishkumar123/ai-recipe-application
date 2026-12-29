"""Allergens, diet rules and the keyword lists behind the allergen warnings on recipe cards.

The browser does the matching (static/chat.js `injectAllergenInfo`) against the ingredient
names; this module is the single source of the data, sent to the page as JSON via
`client_config()`. The AI also tags every recipe with allergen keys from ALLERGENS.
"""

# key → (label, emoji, keywords, phrases to ignore before matching)
# Keywords match whole words, with simple plurals (egg → eggs, anchovy → anchovies).
ALLERGENS = {
    "peanuts": ("Peanuts", "🥜", ["peanut", "groundnut", "monkey nut", "satay"], []),
    "tree_nuts": ("Tree nuts", "🌰", [
        "almond", "cashew", "walnut", "pecan", "pistachio", "hazelnut", "macadamia", "brazil nut",
        "pine nut", "nut", "praline", "marzipan", "frangipane", "pesto", "gianduja", "nutella",
    ], ["peanut", "coconut", "nutmeg", "butternut", "doughnut", "donut", "water chestnut", "nut-free", "nut free"]),
    "milk": ("Milk", "🥛", [
        "milk", "butter", "buttermilk", "cream", "cheese", "yogurt", "yoghurt", "ghee", "paneer", "mozzarella",
        "parmesan", "parmigiano", "cheddar", "feta", "ricotta", "mascarpone", "halloumi", "whey", "casein",
        "curd", "creme fraiche", "crème fraîche", "kefir", "gouda", "brie", "gruyere", "gruyère", "pecorino",
        "ice cream", "custard", "bechamel", "béchamel", "burrata", "camembert", "labneh", "condensed milk",
    ], [
        "coconut milk", "almond milk", "oat milk", "soy milk", "soya milk", "rice milk", "cashew milk", "plant milk",
        "coconut cream", "peanut butter", "almond butter", "cashew butter", "nut butter", "cocoa butter",
        "shea butter", "butter bean", "butternut", "cream of tartar", "bean curd", "dairy-free", "dairy free",
        "vegan butter", "vegan cheese", "plant-based", "vegan cream", "oat cream", "soy cream",
    ]),
    "eggs": ("Eggs", "🥚", ["egg", "yolk", "mayonnaise", "mayo", "meringue", "aioli", "hollandaise"],
             ["egg-free", "egg free", "vegan mayo", "flax egg", "chia egg"]),
    "fish": ("Fish", "🐟", [
        "fish", "salmon", "tuna", "cod", "anchovy", "sardine", "mackerel", "trout", "haddock", "halibut",
        "tilapia", "sea bass", "snapper", "swordfish", "pollock", "herring", "fish sauce", "worcestershire",
        "bonito", "dashi", "katsuobushi", "caviar", "roe",
    ], ["fish-free", "vegan fish sauce", "vegan worcestershire"]),
    "shellfish": ("Shellfish", "🦐", ["shrimp", "prawn", "crab", "lobster", "crayfish", "langoustine", "scampi", "shrimp paste"], []),
    "molluscs": ("Molluscs", "🦪", ["mussel", "clam", "oyster", "scallop", "squid", "calamari", "octopus", "snail", "escargot", "cuttlefish"],
                 ["oyster mushroom", "vegan oyster sauce", "mushroom oyster sauce"]),
    "soy": ("Soy", "🫘", ["soy", "soya", "tofu", "tempeh", "edamame", "miso", "tamari", "natto", "shoyu"], ["soy-free", "soy free"]),
    "gluten": ("Gluten", "🌾", [
        "wheat", "flour", "bread", "breadcrumb", "panko", "pasta", "spaghetti", "penne", "fusilli", "linguine",
        "tagliatelle", "fettuccine", "macaroni", "lasagne", "lasagna", "orzo", "gnocchi", "noodle", "udon",
        "ramen", "couscous", "bulgur", "semolina", "barley", "rye", "spelt", "farro", "seitan", "naan", "pita",
        "tortilla", "baguette", "brioche", "croissant", "bun", "pastry", "filo", "phyllo", "wonton", "dumpling",
        "pizza dough", "cracker", "biscuit", "soy sauce", "beer", "malt", "roti", "chapati", "paratha",
    ], [
        "gluten-free", "gluten free", "rice noodle", "glass noodle", "rice flour", "almond flour", "coconut flour",
        "chickpea flour", "gram flour", "corn flour", "cornflour", "buckwheat", "tapioca flour", "potato flour",
        "corn tortilla", "rice paper", "tamari", "soba", "100% buckwheat", "cassava flour", "oat flour",
    ]),
    "sesame": ("Sesame", "⚪", ["sesame", "tahini", "za'atar", "zaatar", "halva", "gomasio", "furikake"], []),
    "mustard": ("Mustard", "🟡", ["mustard", "dijon"], []),
    "celery": ("Celery", "🥬", ["celery", "celeriac"], []),
    "sulphites": ("Sulphites", "🍷", ["sulphite", "sulfite", "wine", "dried apricot"], ["wine vinegar"]),
    "lupin": ("Lupin", "🌼", ["lupin", "lupine"], []),
}

# Ingredient groups that some diets exclude, beyond the allergens above
GROUPS = {
    "meat": ([
        "beef", "steak", "chicken", "pork", "lamb", "mutton", "veal", "venison", "duck", "turkey", "goat",
        "bacon", "ham", "sausage", "chorizo", "salami", "prosciutto", "pancetta", "guanciale", "pepperoni",
        "mince", "minced meat", "meatball", "lard", "suet", "gelatin", "gelatine", "chicken stock", "beef stock",
        "bone broth", "foie gras", "liver", "oxtail", "brisket", "rib", "meat", "keema", "kebab", "chicken broth",
        "beef broth", "rabbit", "quail",
    ], ["vegetable stock", "vegetable broth", "vegan sausage", "plant-based", "meat-free", "meatless",
        "goat cheese", "goat's cheese", "mushroom stock", "vegan mince", "soy mince"]),
    "pork": (["pork", "bacon", "ham", "prosciutto", "pancetta", "guanciale", "chorizo", "salami", "pepperoni", "lard", "gelatin", "gelatine"],
             ["turkey bacon", "turkey ham", "beef bacon", "vegan bacon"]),
    "alcohol": (["wine", "beer", "rum", "vodka", "brandy", "sherry", "bourbon", "whisky", "whiskey", "sake",
                 "mirin", "cognac", "liqueur", "kirsch", "marsala", "tequila", "gin", "cider", "prosecco",
                 "champagne", "amaretto", "baileys"],
                ["wine vinegar", "rice vinegar", "cider vinegar", "ginger beer", "root beer", "non-alcoholic", "alcohol-free"]),
    "honey": (["honey"], ["honeydew"]),
}

# diet key → (label, allergens it rules out, other groups it rules out)
DIETS = {
    "vegan":       ("Vegan",       ["fish", "shellfish", "molluscs", "milk", "eggs"], ["meat", "honey"]),
    "vegetarian":  ("Vegetarian",  ["fish", "shellfish", "molluscs"], ["meat"]),
    "pescatarian": ("Pescatarian", [], ["meat"]),
    "gluten-free": ("Gluten-Free", ["gluten"], []),
    "dairy-free":  ("Dairy-Free",  ["milk"], []),
    "nut-free":    ("Nut-Free",    ["peanuts", "tree_nuts"], []),
    "halal":       ("Halal",       [], ["pork", "alcohol"]),
    "kosher":      ("Kosher",      ["shellfish", "molluscs"], ["pork"]),
    "low-carb":    ("Low-Carb",    [], []),
}

DIETARY_OPTIONS = [(key, label) for key, (label, _, _) in DIETS.items()]
ALLERGY_OPTIONS = [(key, label, emoji) for key, (label, emoji, _, _) in ALLERGENS.items()]

MAX_AVOID = 20
MAX_AVOID_LEN = 40


def clean_avoid_list(values) -> list[str]:
    """User's "ingredients I avoid": trimmed, de-duplicated, at most 20 short entries."""
    if isinstance(values, str):
        values = values.split(",")
    seen, out = set(), []
    for v in values if isinstance(values, list) else []:
        item = " ".join(str(v).split())[:MAX_AVOID_LEN].strip(" ,.")
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out[:MAX_AVOID]


def allergy_labels(keys) -> list[str]:
    return [ALLERGENS[k][0] for k in keys if k in ALLERGENS]


def client_config(user) -> dict:
    """Rules + the viewer's own profile for the recipe-card warnings (chat.js)."""
    profile = None
    if user.is_authenticated:
        profile = {
            "allergies": [a for a in user.allergies if a in ALLERGENS],
            "diets": [d for d in user.dietary_restrictions if d in DIETS],
            "avoid": user.avoid_ingredients,
        }
    from ui.i18n import gettext as _t   # labels are shown on the page; keywords stay English (the AI writes them)
    return {
        "allergens": {k: {"label": _t(label), "emoji": emoji, "keywords": kws, "ignore": ignore}
                      for k, (label, emoji, kws, ignore) in ALLERGENS.items()},
        "groups": {k: {"keywords": kws, "ignore": ignore} for k, (kws, ignore) in GROUPS.items()},
        "diets": {k: {"label": _t(label), "allergens": alls, "groups": groups} for k, (label, alls, groups) in DIETS.items()},
        "profile": profile,
    }
