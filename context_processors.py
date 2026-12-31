from django.utils import timezone
from datetime import timedelta

VALID_LANGUAGES = ("English", "Hindi", "Spanish", "French", "Japanese")

SIDEBAR_PAGE_SIZE = 30   # unpinned chats in the sidebar before "Show more chats"
SIDEBAR_SECTIONS = (("today", "Today"), ("yesterday", "Yesterday"), ("week", "Last 7 days"), ("older", "Older"))


def bucket_starts():
    """Start of today, yesterday and seven days ago, for grouping sidebar chats by date."""
    today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return today, today - timedelta(days=1), today - timedelta(days=7)


def chat_bucket(chat, starts) -> str:
    today, yesterday, week = starts
    if chat.created_at >= today:
        return "today"
    if chat.created_at >= yesterday:
        return "yesterday"
    return "week" if chat.created_at >= week else "older"


def context_processors(request):
    ctx = {
        "theme": request.session.get("theme", "light"),
        "language": getattr(request, "ui_language", request.session.get("language", "English")),
        "font": request.session.get("font", "system"),
        "name": request.user.name if request.user.is_authenticated else "Guest",
        "chats_pinned": [],
        "chats_today": [],
        "chats_yesterday": [],
        "chats_week": [],
        "chats_older": [],
        "unread_notifications_count": 0,
    }
    from ui.i18n import catalog_version, code_for
    ctx["ui_code"] = code_for(ctx["language"])
    ctx["i18n_version"] = catalog_version(ctx["ui_code"])
    from billing.plans import PLANS, billing_enabled, effective_plan, free_plan_name, is_admin, trial_status
    ctx["billing_enabled"] = billing_enabled()
    ctx["user_plan"] = effective_plan(request.user)
    ctx["user_is_admin"] = is_admin(request.user)
    ctx["user_plan_name"] = ("Admin" if ctx["user_is_admin"]
                             else free_plan_name() if ctx["user_plan"] == "free" else PLANS[ctx["user_plan"]]["name"])
    ctx["trial"] = trial_status(request.user)   # None unless on the Free trial with billing on
    from django.conf import settings
    ctx["image_to_recipe_enabled"] = settings.IMAGE_TO_RECIPE_ENABLED   # off → "Coming soon" in the + menu
    ctx["apple_signin_enabled"] = settings.APPLE_SIGNIN_ENABLED         # off → no Apple button in the sign-in box
    # Signed-out visitor who opened someone's invite link: "Sign in to get a free month of Plus"
    if not request.user.is_authenticated and request.session.get("referral_code"):
        from billing.referrals import display_name, referrer_for_code
        referrer = referrer_for_code(request.session["referral_code"])
        if referrer:
            ctx["referral_invite"] = {"name": display_name(referrer)}
    # Opened a household join link before signing in: "Alex invited you to their household"
    if request.user.is_authenticated and request.session.get("household_invite"):
        from shopping.household_views import pending_invite
        ctx["household_invite"] = pending_invite(request)
    if request.user.is_authenticated and not request.user.onboarded:
        ctx["onboarding"] = onboarding_context()
    if request.user.is_authenticated:
        # Every pinned chat, then only the newest SIDEBAR_PAGE_SIZE others: the sidebar loads
        # older ones as it scrolls (/chat/api/sidebar-chats/), so a long history stays cheap.
        visible = request.user.chats.filter(is_archived=False)
        ctx["chats_pinned"] = list(visible.filter(is_pinned=True).order_by("-created_at"))
        recent = list(visible.filter(is_pinned=False).order_by("-created_at", "-id")[:SIDEBAR_PAGE_SIZE + 1])
        if len(recent) > SIDEBAR_PAGE_SIZE:
            recent = recent[:SIDEBAR_PAGE_SIZE]
            ctx["sidebar_more_before"] = str(recent[-1].id)
        starts = bucket_starts()
        for chat in recent:
            ctx[f"chats_{chat_bucket(chat, starts)}"].append(chat)
        ctx["sidebar_sections"] = [{"key": key, "label": label, "chats": ctx[f"chats_{key}"]}
                                   for key, label in SIDEBAR_SECTIONS]

        # Locked chats (chat_lock.py): the lock modal needs to know whether a passcode exists,
        # and the ⋯ menu whether locked chats are open in this session right now.
        from ai_recipe_app import chat_lock
        ctx["chat_lock"] = {"has_passcode": chat_lock.has_passcode(request.user),
                            "unlocked_until": int(chat_lock.unlock_until(request))}

        from authentication.models import Notification
        ctx["unread_notifications_count"] = Notification.objects.filter(
            user=request.user, is_read=False
        ).count()
    return ctx


def onboarding_context() -> dict:
    """Options for the welcome setup shown to new accounts (templates/partials/onboarding.html)."""
    from authentication.diet import ALLERGY_OPTIONS, DIETARY_OPTIONS
    from authentication.models import User
    from authentication.views import CUISINE_OPTIONS
    from billing.plans import billing_enabled, paid_plans_enabled
    from billing.views import plan_cards
    from django.conf import settings

    return {
        "skills": User.SKILL_CHOICES,
        "diets": DIETARY_OPTIONS,
        "allergies": ALLERGY_OPTIONS,
        "cuisines": CUISINE_OPTIONS,
        "plans": plan_cards() if billing_enabled() and paid_plans_enabled() else [],   # no plan step while they're coming soon
        "trial_days": settings.FREE_TRIAL_DAYS,
    }
