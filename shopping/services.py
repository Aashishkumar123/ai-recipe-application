from langchain_core.messages import HumanMessage
from loguru import logger

from ai_recipe_app.prompt import MEAL_PLAN_SHOPPING_PROMPT
from integrations.services import parse_bot_json

MEALS = ("breakfast", "lunch", "dinner")
MAX_DAYS = 14
MAX_ITEMS = 150


class ShoppingListError(Exception):
    pass


def clean_meal_plan(days) -> list[dict]:
    """Keep only {day, breakfast, lunch, dinner} string fields from the client-sent plan."""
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
    if user is not None and getattr(user, "personalization_enabled", False) and user.dietary_restrictions:
        diet = f"\nDietary restrictions to respect: {', '.join(r.title() for r in user.dietary_restrictions)}\n"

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
