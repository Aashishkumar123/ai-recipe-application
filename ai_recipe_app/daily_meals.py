"""Today's menu: breakfast, lunch, snack and dinner ideas for one person, new each day.

Made once a day per person with the default model and stored in DailyMeals, so reopening the chat
is free. The prompt gets their preferences, pantry and the last 7 days of ideas (so nothing repeats);
"New ideas" makes a fresh set up to MAX_SHUFFLES times a day.
"""
from datetime import date, timedelta

from django.utils import timezone
from loguru import logger

from .models import DailyMeals

MEALS = ("breakfast", "lunch", "snack", "dinner")
MAX_SHUFFLES = 3
RECENT_DAYS = 7


class MealsUnavailable(Exception):
    """The model failed or sent back something unusable."""


def today_for(raw: str | None) -> date:
    """The visitor's date (sent by the page, so the menu turns over at their midnight). Anything more
    than a day from the server's date is ignored."""
    server = timezone.localdate()
    try:
        day = date.fromisoformat(raw or "")
    except ValueError:
        return server
    return day if abs((day - server).days) <= 1 else server


def _profile(user) -> str:
    from authentication.notify import _profile_lines

    lines = _profile_lines(user)
    if user.personalization_enabled and user.cooking_skill:
        lines += f"Cooking skill: {user.cooking_skill.capitalize()}\n"
    return lines.strip() or "No preferences given."


def _recent(user, day: date, also: list[str]) -> str:
    """Dishes from the last week's menus (titles and backups) plus recent chat titles."""
    seen: list[str] = list(also)
    for meals in (DailyMeals.objects.filter(user=user, day__gte=day - timedelta(days=RECENT_DAYS), day__lt=day)
                  .values_list("meals", flat=True)):
        for m in meals or []:
            seen += [m.get("title", ""), m.get("backup", "")]
    seen += user.chats.filter(created_at__gte=timezone.now() - timedelta(days=RECENT_DAYS)) \
                      .order_by("-created_at").values_list("title", flat=True)[:15]
    unique = list(dict.fromkeys(s.strip() for s in seen if s and s.strip()))
    return ", ".join(unique[:60]) or "nothing yet"


def _pantry(user, day: date) -> tuple[str, str, set[str]]:
    from django.db.models import F

    from shopping.household import pantry_for

    items = list(pantry_for(user).order_by(F("expires_on").asc(nulls_last=True), "name").values_list("name", "expires_on")[:40])
    names = [n for n, _ in items]
    soon = [n for n, exp in items if exp and exp <= day + timedelta(days=2)]
    return ", ".join(names) or "nothing listed", ", ".join(soon) or "nothing", {n.lower() for n in names}


def _clean(data, pantry_names: set[str]) -> list[dict]:
    raw = (data or {}).get("meals") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    by_meal: dict[str, dict] = {}
    for m in raw:
        if not isinstance(m, dict):
            continue
        meal = str(m.get("meal", "")).strip().lower()
        title = str(m.get("title", "")).strip()[:60]
        if meal not in MEALS or not title or meal in by_meal:
            continue
        try:
            minutes = int(m.get("minutes"))
            minutes = minutes if 1 <= minutes <= 600 else None
        except (TypeError, ValueError):
            minutes = None
        uses = m.get("uses") if isinstance(m.get("uses"), list) else []
        by_meal[meal] = {
            "meal": meal,
            "emoji": str(m.get("emoji", "")).strip()[:4] or "🍽️",
            "title": title,
            "why": str(m.get("why", "")).strip()[:120],
            "minutes": minutes,
            # only items really in the pantry, so "Uses …" is never made up
            "uses": [str(u).strip()[:40] for u in uses if str(u).strip().lower() in pantry_names][:3],
            "backup": str(m.get("backup", "")).strip()[:60],
        }
    return [by_meal[k] for k in MEALS if k in by_meal]


def generate(user, day: date, language: str, avoid: list[str] | None = None) -> list[dict]:
    from langchain_core.messages import HumanMessage

    from integrations.services import parse_bot_json

    from .chat import _parser, llm
    from .prompt import DAILY_MEALS_PROMPT

    pantry, expiring, pantry_names = _pantry(user, day)
    weekend = day.weekday() >= 5
    prompt = DAILY_MEALS_PROMPT.substitute(
        today=f"{day:%A}, {day.day} {day:%B %Y}",
        profile=_profile(user),
        pantry=pantry,
        expiring=expiring,
        recent=_recent(user, day, avoid or []),
        day_rule=("It's the weekend: dinner can take longer or be a treat." if weekend
                  else "It's a weekday: keep lunch and dinner under 35 minutes."),
        language=language,
    )
    try:
        meals = _clean(parse_bot_json((llm | _parser).invoke([HumanMessage(content=prompt)])), pantry_names)
    except Exception:
        logger.exception("daily meals LLM call failed | user={}", user.pk)
        raise MealsUnavailable from None
    if len(meals) < 3:
        logger.warning("daily meals unusable reply | user={} meals={}", user.pk, len(meals))
        raise MealsUnavailable
    logger.info("daily meals made | user={} day={} titles={}", user.pk, day, [m["title"] for m in meals])
    return meals


def _translate(meals: list[dict], language: str) -> list[dict] | None:
    """The same dishes in another language: only the words change (times, emoji and pantry names stay)."""
    import json

    from langchain_core.messages import HumanMessage

    from integrations.services import parse_bot_json

    from .chat import _parser, llm
    from .prompt import DAILY_MEALS_TRANSLATE_PROMPT

    source = [{"meal": m["meal"], "title": m.get("title", ""), "why": m.get("why", ""), "backup": m.get("backup", "")}
              for m in meals]
    try:
        data = parse_bot_json((llm | _parser).invoke([HumanMessage(content=DAILY_MEALS_TRANSLATE_PROMPT.substitute(
            language=language, meals=json.dumps({"meals": source}, ensure_ascii=False)))]))
    except Exception:
        logger.exception("daily meals translation failed | language={}", language)
        return None
    raw = (data or {}).get("meals") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return None
    by_meal = {str(m.get("meal", "")).lower(): m for m in raw if isinstance(m, dict)}
    out = []
    for m in meals:
        t = by_meal.get(m["meal"])
        if not t or not str(t.get("title", "")).strip():
            return None   # incomplete: don't keep a half-translated menu
        out.append({**m, "title": str(t["title"]).strip()[:60], "why": str(t.get("why", "")).strip()[:120],
                    "backup": str(t.get("backup", "")).strip()[:60] if m.get("backup") else ""})
    return out


def meals_for(row: DailyMeals, language: str) -> list[dict]:
    """The day's meals in this language: the menu as made, or its saved translation (translated now if new).
    Switching language keeps the same dishes; if the translation fails, the menu shows as made."""
    if row.language == language:
        return row.meals
    if language in (row.translations or {}):
        return row.translations[language]
    translated = _translate(row.meals, language)
    if translated is None:
        return row.meals
    row.translations = {**(row.translations or {}), language: translated}
    row.save(update_fields=["translations", "updated_at"])
    logger.info("daily meals translated | user={} day={} language={}", row.user_id, row.day, language)
    return translated


def todays_menu(user, day: date, language: str) -> tuple[DailyMeals, list[dict]]:
    """The day's menu (made now if there isn't one) and its meals in this language."""
    row = DailyMeals.objects.filter(user=user, day=day).first()
    if not row or not row.meals:
        meals = generate(user, day, language)
        row, _ = DailyMeals.objects.update_or_create(user=user, day=day,
                                                     defaults={"meals": meals, "language": language, "translations": {}})
        return row, meals
    return row, meals_for(row, language)


def shuffle(user, day: date, language: str) -> tuple[DailyMeals, list[dict]] | None:
    """A fresh set for the day (older translations are dropped); None once MAX_SHUFFLES are used."""
    row = DailyMeals.objects.filter(user=user, day=day).first()
    if row and row.shuffles >= MAX_SHUFFLES:
        return None
    shown = [t for m in (row.meals if row else []) for t in (m.get("title", ""), m.get("backup", ""))]
    meals = generate(user, day, language, avoid=shown)
    row, _ = DailyMeals.objects.update_or_create(
        user=user, day=day,
        defaults={"meals": meals, "language": language, "translations": {}, "shuffles": (row.shuffles if row else 0) + 1})
    return row, meals
