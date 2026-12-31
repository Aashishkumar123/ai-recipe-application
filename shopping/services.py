from langchain_core.messages import HumanMessage
from loguru import logger

from ai_recipe_app.prompt import AISLE_CLASSIFY_PROMPT, MEAL_PLAN_SHOPPING_PROMPT
from authentication.diet import allergy_labels
from integrations.services import parse_bot_json

from .aisles import AISLES

MEALS = ("breakfast", "lunch", "dinner", "snack")
MAX_DAYS = 14
MAX_ITEMS = 150


class ShoppingListError(Exception):
    pass


def clean_meal_plan(days) -> list[dict]:
    """Keep only {day, breakfast, lunch, dinner, snack} string fields from the client-sent plan."""
    if not isinstance(days, list):
        return []
    cleaned = []
    for day in days[:MAX_DAYS]:
        if not isinstance(day, dict):
            continue
        entry = {"day": str(day.get("day", "")).strip()[:30]}
        for meal in MEALS:
            name = str(day.get(meal) or "").strip()[:80]
            if name:
                entry[meal] = name
        if len(entry) > 1:
            cleaned.append(entry)
    return cleaned


def meal_plan_shopping_items(title: str, days: list[dict], servings: int, language: str, user=None) -> list[str]:
    """Ask the LLM for one merged shopping list covering every dish in the plan."""
    from ai_recipe_app.chat import llm, _parser

    meals = "\n".join(
        f"- {d['day'] or 'Day'}: " + "; ".join(f"{m}: {d[m]}" for m in MEALS if m in d)
        for d in days
    )
    diet = ""
    if user is not None and getattr(user, "personalization_enabled", False):
        rules = []
        if user.dietary_restrictions:
            rules.append(f"Dietary restrictions to respect: {', '.join(r.title() for r in user.dietary_restrictions)}")
        if user.allergies:
            rules.append(f"Allergies — never list these or anything containing them: {', '.join(allergy_labels(user.allergies))}")
        diet = f"\n{chr(10).join(rules)}\n" if rules else ""

    prompt = MEAL_PLAN_SHOPPING_PROMPT.substitute(
        title=title or "Meal plan", meals=meals, servings=servings, diet=diet, language=language,
    )
    try:
        raw = (llm | _parser).invoke([HumanMessage(content=prompt)])
    except Exception as exc:
        logger.exception("meal plan shopping list failed | title={!r}", title)
        raise ShoppingListError("Couldn't build the shopping list. Please try again.") from exc

    data = parse_bot_json(raw)
    items = data.get("items") if data else None
    if not isinstance(items, list):
        logger.warning("meal plan shopping list unparseable | raw={!r}", raw[:300])
        raise ShoppingListError("Couldn't build the shopping list. Please try again.")
    cleaned = [" ".join(str(i).split())[:300] for i in items if str(i).strip()]
    return cleaned[:MAX_ITEMS]


def classify_aisles(texts: list[str]) -> list[str]:
    """Sort items the keyword classifier couldn't place, in one LLM call. Returns an aisle key per item."""
    from ai_recipe_app.chat import llm, _parser

    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(texts))
    prompt = AISLE_CLASSIFY_PROMPT.substitute(
        aisles=", ".join(k for k in AISLES if k != "other"), items=numbered,
    )
    try:
        raw = (llm | _parser).invoke([HumanMessage(content=prompt)])
    except Exception as exc:
        logger.exception("aisle classification failed | items={}", len(texts))
        raise ShoppingListError("Couldn't sort the items into aisles.") from exc
    data = parse_bot_json(raw) or {}
    answers = data.get("aisles") if isinstance(data.get("aisles"), list) else []
    # Anything missing or not a known aisle goes to "other" so it isn't retried forever
    return [a if i < len(answers) and (a := str(answers[i]).strip().lower()) in AISLES else "other"
            for i in range(len(texts))]
