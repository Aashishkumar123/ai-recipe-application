"""Scheduled notifications: weekly digest, recipe suggestions and tips & updates.

Each one is saved to the in-app bell and emailed, with a signed one-click unsubscribe link
that turns off just that type. `manage.py send_notifications` (run daily from cron) decides
who is due; this module builds and delivers the content.
"""
from datetime import timedelta
from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.core import signing
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone, translation
from langchain_core.messages import HumanMessage
from loguru import logger

from ui.i18n import CODES, gettext as _t, user_code

from .diet import allergy_labels
from .models import Notification

# Settings switch for each notification kind
PREFS = {
    "weekly_digest":      ("notif_weekly_digest", "Weekly digest"),
    "recipe_suggestions": ("notif_recipe_suggestions", "Recipe suggestions"),
    "expiring":           ("notif_expiry_reminders", "Use-it-up reminders"),
    "recipe_tip":         ("notif_tips_updates", "Tips & updates"),
    "announcement":       ("notif_tips_updates", "Tips & updates"),
}
UNSUBSCRIBE_SALT = "notification-unsubscribe"


def in_their_language(fn):
    """Build and send in the user's own interface language (these run from cron, not a request)."""
    @wraps(fn)
    def wrapper(user, *args, **kwargs):
        with translation.override(user_code(user)):
            return fn(user, *args, **kwargs)
    return wrapper


def _language_line(user) -> str:
    """For the AI prompts: write in the user's language."""
    return f"\nWrite every text field in {CODES.get(user_code(user), 'English')}.\n"
WEEK = timedelta(days=7)


def absolute(path: str) -> str:
    return path if path.startswith(("http://", "https://")) else f"{settings.SITE_URL}{path}"


# ── Unsubscribe links ─────────────────────────────────────────

def unsubscribe_token(user, kind: str) -> str:
    return signing.dumps({"u": user.pk, "p": PREFS[kind][0]}, salt=UNSUBSCRIBE_SALT)


def read_unsubscribe_token(token: str):
    """(user_id, pref_field) or None if the link is invalid."""
    try:
        data = signing.loads(token, salt=UNSUBSCRIBE_SALT)
    except signing.BadSignature:
        return None
    pref = data.get("p")
    if pref not in {p for p, _ in PREFS.values()}:
        return None
    return data.get("u"), pref


# ── Delivery ──────────────────────────────────────────────────

def deliver(user, kind: str, *, title: str, body: str, link: str = "", intro: str = "",
            items: list[dict] | None = None, cta: str = "") -> Notification:
    """Save to the bell and email it. items: [{"title", "note", "link"}] shown as a list in the email."""
    notification = Notification.objects.create(user=user, type=kind, title=title[:255], body=body, link=link)
    unsubscribe_url = absolute(f"/auth/unsubscribe/{unsubscribe_token(user, kind)}/")
    cta = cta or _t("Open Recipe Chef")
    context = {
        "ui_code": translation.get_language() or "en",
        "title": title,
        "intro": intro or body,
        "items": [{**i, "link": absolute(i["link"]) if i.get("link") else ""} for i in (items or [])],
        "cta": cta,
        "cta_url": absolute(link or "/chat/"),
        "pref_label": _t(PREFS[kind][1]),
        "unsubscribe_url": unsubscribe_url,
        "settings_url": absolute("/auth/settings/"),
        "logo_url": absolute("/static/icons/icon-192.png"),
    }
    email = EmailMultiAlternatives(
        subject=title,
        body=render_to_string("emails/notification.txt", context),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
        headers={
            "List-Unsubscribe": f"<{unsubscribe_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )
    email.attach_alternative(render_to_string("emails/notification.html", context), "text/html")
    try:
        email.send()
    except Exception:
        # The bell copy is already saved; a mail outage shouldn't stop the rest of the run
        logger.exception("notification email failed | user={} kind={}", user.pk, kind)
    return notification


def _llm_json(prompt: str) -> dict | None:
    from ai_recipe_app.chat import llm, _parser
    from integrations.services import parse_bot_json

    try:
        return parse_bot_json((llm | _parser).invoke([HumanMessage(content=prompt)]))
    except Exception:
        logger.exception("notification LLM call failed")
        return None


def _profile_lines(user) -> str:
    if not user.personalization_enabled:
        return ""
    lines = []
    if user.dietary_restrictions:
        lines.append(f"Dietary restrictions: {', '.join(r.title() for r in user.dietary_restrictions)}")
    if user.allergies:
        lines.append(f"Allergies (never suggest dishes built on these): {', '.join(allergy_labels(user.allergies))}")
    if user.avoid_ingredients:
        lines.append(f"Ingredients they avoid: {', '.join(user.avoid_ingredients)}")
    if user.cuisine_preferences:
        lines.append(f"Favourite cuisines: {', '.join(c.title() for c in user.cuisine_preferences)}")
    return ("\n".join(lines) + "\n") if lines else ""


# ── Weekly digest ─────────────────────────────────────────────

@in_their_language
def send_weekly_digest(user) -> Notification | None:
    """Sunday summary of the cookbook, shopping lists and pantry. Skipped when there's nothing to report."""
    from cookbook.models import SavedRecipe
    from shopping.models import ShoppingItem

    since = timezone.now() - WEEK
    new_recipes = list(SavedRecipe.objects.filter(user=user, created_at__gte=since).order_by("-created_at")[:5])
    total_saved = SavedRecipe.objects.filter(user=user).count()
    from shopping.household import lists_for, pantry_for
    open_items = ShoppingItem.objects.filter(shopping_list__in=lists_for(user), checked=False).count()
    pantry_count = pantry_for(user).count()
    expiring_week = pantry_for(user).filter(expires_on__lte=timezone.localdate() + WEEK).count()
    chats_this_week = user.chats.filter(created_at__gte=since).count()
    if not (new_recipes or chats_this_week or open_items):
        return None

    def plural(n, one, many):
        return _t(one if n == 1 else many, n=n)

    parts = []
    if new_recipes:
        parts.append(plural(len(new_recipes), "{n} new recipe saved", "{n} new recipes saved"))
    if open_items:
        parts.append(plural(open_items, "{n} item on your shopping lists", "{n} items on your shopping lists"))
    if pantry_count:
        parts.append(_t("{n} in your pantry", n=pantry_count))
    if expiring_week:
        parts.append(_t("{n} to use up this week", n=expiring_week))
    body = " · ".join(parts) or plural(chats_this_week, "{n} chat this week", "{n} chats this week")

    items = [{"title": r.title, "note": " · ".join(filter(None, [r.cuisine, _t("{n} min", n=r.total_minutes) if r.total_minutes else ""])),
              "link": f"/cookbook/{r.id}/"} for r in new_recipes]
    intro = (plural(len(new_recipes), "This week you saved {n} recipe", "This week you saved {n} recipes") + " "
             + _t("({n} in your cookbook).", n=total_saved)) if new_recipes else _t("You have {n} recipes in your cookbook.", n=total_saved)
    if open_items:
        intro += " " + plural(open_items, "{n} item still to buy.", "{n} items still to buy.")
    return deliver(user, "weekly_digest", title=_t("Your week in the kitchen 🍳"), body=body, link="/cookbook/",
                   intro=intro, items=items, cta=_t("Open My Recipes"))


# ── Recipe suggestions ────────────────────────────────────────

@in_their_language
def send_recipe_suggestions(user) -> Notification | None:
    from ai_recipe_app.prompt import RECIPE_SUGGESTIONS_PROMPT
    from billing.plans import can

    if not can(user, "ai_planning"):
        return None   # weekly recipe ideas are a Plus feature

    history = list(user.chats.order_by("-created_at").values_list("title", flat=True)[:15])
    profile = _profile_lines(user)
    if not history and not profile:
        return None   # nothing to personalise from yet
    data = _llm_json(RECIPE_SUGGESTIONS_PROMPT.substitute(
        history=", ".join(history) or "nothing yet", profile=profile) + _language_line(user))
    raw = (data or {}).get("suggestions")
    suggestions = [s for s in raw if isinstance(s, dict) and str(s.get("title", "")).strip()][:3] if isinstance(raw, list) else []
    if not suggestions:
        return None

    items = [{"title": str(s["title"]).strip()[:80], "note": str(s.get("why", "")).strip()[:160],
              "link": f"/chat/?q={quote(str(s['title']).strip()[:80])}"} for s in suggestions]
    return deliver(user, "recipe_suggestions",
                   title=_t("3 recipe ideas for this week"),
                   body=" · ".join(i["title"] for i in items),
                   link=items[0]["link"],
                   intro=_t("Picked from what you've been cooking lately. Tap one to get the full recipe."),
                   items=items, cta=_t("Cook {dish}", dish=items[0]["title"]))


# ── Tips & updates ────────────────────────────────────────────

@in_their_language
def send_weekly_tip(user) -> Notification | None:
    from ai_recipe_app.prompt import WEEKLY_TIP_PROMPT

    recent = list(Notification.objects.filter(user=user, type="recipe_tip").values_list("title", flat=True)[:8])
    data = _llm_json(WEEKLY_TIP_PROMPT.substitute(
        skill=user.cooking_skill or "intermediate", profile=_profile_lines(user), avoid=", ".join(recent) or "none")
        + _language_line(user))
    title, tip = str((data or {}).get("title", "")).strip(), str((data or {}).get("tip", "")).strip()
    if not title or not tip:
        return None
    return deliver(user, "recipe_tip", title=f"💡 {title[:120]}", body=tip[:600], link="/chat/",
                   cta=_t("Start cooking"))


def send_announcement(announcement, users) -> int:
    count = 0
    for user in users:
        with translation.override(user_code(user)):   # the announcement is as written; the email around it isn't
            deliver(user, "announcement", title=announcement.title, body=announcement.body,
                    link=announcement.link, cta=_t("Take a look") if announcement.link else _t("Open Recipe Chef"))
        count += 1
    announcement.sent_at = timezone.now()
    announcement.recipients = count
    announcement.save(update_fields=["sent_at", "recipients"])
    return count


# ── Use-it-up reminders ───────────────────────────────────────

def send_expiry_reminders(user) -> Notification | None:
    """Pantry items going off today or tomorrow (or just gone), each reminded about once per date."""
    from shopping.expiry import when_text
    from shopping.household import active_household, pantry_for
    from shopping.models import PantryItem

    today = timezone.localdate()
    items = list(pantry_for(user).filter(
        expires_on__gte=today - timedelta(days=1), expires_on__lte=today + timedelta(days=1),
        expiry_notified_on__isnull=True,
    ).order_by("expires_on", "name"))
    if not items:
        return None
    # A shared pantry: everyone in the household who wants these reminders gets this one now
    # (the items are then marked, so the others aren't reminded again when the loop reaches them)
    household = active_household(user)
    others = [] if household is None else [
        m.user for m in household.members.select_related("user")
        if m.user_id != user.pk and m.user.is_active and m.user.notif_expiry_reminders]
    names = [i.name for i in items]
    for recipient in [user, *others]:
        sent = _deliver_expiry(recipient, items, names, today, when_text)
        if recipient is user:
            notification = sent
    PantryItem.objects.filter(pk__in=[i.pk for i in items]).update(expiry_notified_on=today)
    return notification


@in_their_language
def _deliver_expiry(user, items, names, today, when_text) -> Notification:
    shown = ", ".join(names[:3]) + (" " + _t("+{n} more", n=len(names) - 3) if len(names) > 3 else "")
    return deliver(
        user, "expiring",
        title=_t("Use up soon: {items}", items=shown),
        body=" · ".join(f"{i.name} ({when_text(i.expires_on, today)})" for i in items[:6]),
        intro=_t("These are about to go off. Cook something with them before they go to waste."),
        items=[{"title": i.name, "note": ("~" if i.expiry_estimated else "") + _t("use by {when}", when=when_text(i.expires_on, today)), "link": ""}
               for i in items[:10]],
        link="/chat/?pantry=expiring", cta=_t("Cook with them"),
    )


def due(user, field: str, now=None) -> bool:
    last = getattr(user, field)
    return last is None or (now or timezone.now()) - last >= WEEK - timedelta(hours=1)


