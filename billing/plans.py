"""What each plan includes, and the checks the rest of the app uses.

Billing is off until STRIPE_SECRET_KEY is set; while it's off everyone is treated as Pro, so the
app behaves exactly as it did before subscriptions existed.
"""
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone

PLANS = {
    "free": {"name": "Free trial", "rank": 0, "daily_recipes": 10,
             "features": ["7 days free — 10 recipes a day", "Recipe Chef default model", "Cookbook, shopping lists & pantry"]},
    "plus": {"name": "Plus", "rank": 1, "daily_recipes": 50,
             "features": ["Everything in the free trial, with no time limit", "Fast AI models: GPT-6.2 Sol, Claude Sonnet & Haiku, Gemini Flash, Mistral Small",
                          "50 recipes a day", "Meal plan → shopping list, AI aisle sorting, weekly recipe ideas"]},
    "pro":  {"name": "Pro", "rank": 2, "daily_recipes": 300,   # "unlimited" with a fair-use cap
             "features": ["Everything in Plus", "Most capable models: GPT-6.3 Astra, Claude Opus, Gemini 4 Hydrogen, Mistral Large",
                          "Unlimited recipes (fair use)", "Household sharing: lists & pantry with up to 6 people, live",
                          "Integrations: calendar, Todoist, webhooks, API"]},
}

# Lowest plan that includes each gated feature
FEATURES = {
    "ai_planning": "plus",    # meal plan → shopping list, AI aisle sorting, weekly recipe suggestions
    "integrations": "pro",    # calendar feed, Todoist, webhooks, personal API token
    "household": "pro",       # shared lists & pantry (only the household's owner needs it)
}
FEATURE_NAMES = {"ai_planning": "AI planning features", "integrations": "Integrations", "household": "Shared lists & pantry"}
PAID_STATUSES = {"active", "trialing", "past_due"}   # past_due: Stripe is still retrying the card


def billing_enabled() -> bool:
    return bool(settings.STRIPE_SECRET_KEY)


def paid_plans_enabled() -> bool:
    """Plus and Pro can be bought (otherwise they show as "Coming soon"; see PAID_PLANS_ENABLED)."""
    return settings.PAID_PLANS_ENABLED


def is_admin(user) -> bool:
    """Staff and superusers: every model and feature, and no daily limit."""
    return bool(getattr(user, "is_authenticated", False) and (user.is_staff or user.is_superuser))


def effective_plan(user) -> str:
    if not billing_enabled():
        return "pro"
    if not getattr(user, "is_authenticated", False):
        return "free"
    if is_admin(user):
        return "pro"
    sub = getattr(user, "subscription", None)   # RelatedObjectDoesNotExist is an AttributeError
    if sub is None:
        return "free"
    if sub.comp_plan:
        return sub.comp_plan
    plan = sub.plan if sub.status in PAID_STATUSES else "free"
    # A referral month gives Plus; it never lowers a higher paid plan
    if sub.reward_until and sub.reward_until > timezone.now() and PLANS[plan]["rank"] < PLANS["plus"]["rank"]:
        return "plus"
    return plan


def plan_at_least(plan: str, required: str) -> bool:
    return PLANS[plan]["rank"] >= PLANS[required]["rank"]


def can(user, feature: str) -> bool:
    return plan_at_least(effective_plan(user), FEATURES[feature])


def upgrade_message(feature: str) -> dict:
    required = FEATURES[feature]
    from ui.i18n import gettext as _t
    return {
        "error": _t("{feature} are part of {plan}.", feature=_t(FEATURE_NAMES[feature]), plan=_t(PLANS[required]["name"])),
        "upgrade_url": "/billing/",
        "required_plan": required,
    }


def requires_feature(feature: str):
    """View decorator: 402 with an upgrade link unless the user's plan includes `feature`."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not can(request.user, feature):
                return JsonResponse(upgrade_message(feature), status=402)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


# ── Free trial ────────────────────────────────────────────────
# The Free plan is a trial of FREE_TRIAL_DAYS from User.trial_started_at (sign-up, or when the trial
# launched for older accounts). Afterwards new recipes need Plus or Pro; everything saved stays.
# While Plus and Pro are "Coming soon" (PAID_PLANS_ENABLED off) there's no trial: the Free plan is
# just Free, with its daily allowance and no end date, since there'd be nothing to upgrade to.


def free_plan_name() -> str:
    """"Free trial" while paid plans are on sale, plain "Free" while they're coming soon."""
    return PLANS["free"]["name"] if paid_plans_enabled() else "Free"

def trial_ends_at(user):
    from datetime import timedelta
    return user.trial_started_at + timedelta(days=settings.FREE_TRIAL_DAYS)


def on_trial(user) -> bool:
    """Signed in, billing on, and on the Free plan (paid, comped and admin accounts aren't)."""
    return (billing_enabled() and paid_plans_enabled() and getattr(user, "is_authenticated", False)
            and not is_admin(user) and effective_plan(user) == "free")


def trial_days_left(user) -> int | None:
    """Whole days of trial left (0 = ended); None when the user isn't on the trial."""
    if not on_trial(user):
        return None
    import math
    seconds = (trial_ends_at(user) - timezone.now()).total_seconds()
    return max(0, math.ceil(seconds / 86400))


def trial_ended(user) -> bool:
    return trial_days_left(user) == 0


def trial_status(user) -> dict | None:
    """For templates: {"days_left", "ended", "ends_at"} while on the Free plan."""
    days = trial_days_left(user)
    if days is None:
        return None
    return {"days_left": days, "ended": days == 0, "ends_at": trial_ends_at(user)}


# ── Daily recipe limit ────────────────────────────────────────

def daily_limit(user) -> int | None:
    """Recipes a day on the user's plan; None means unlimited (admins)."""
    return None if is_admin(user) else PLANS[effective_plan(user)]["daily_recipes"]


def recipes_used_today(request) -> int:
    from .models import DailyUsage
    today = timezone.localdate()
    if request.user.is_authenticated:
        usage = DailyUsage.objects.filter(user=request.user, date=today).first()
        return usage.recipes if usage else 0
    usage = request.session.get("recipe_usage", {})
    return usage.get("count", 0) if usage.get("date") == today.isoformat() else 0


def record_recipe(request) -> None:
    from django.db.models import F

    from .models import DailyUsage
    today = timezone.localdate()
    if request.user.is_authenticated:
        usage, _ = DailyUsage.objects.get_or_create(user=request.user, date=today)
        DailyUsage.objects.filter(pk=usage.pk).update(recipes=F("recipes") + 1)
        from .referrals import qualify
        qualify(request.user)   # a referred friend's first recipe earns their referrer a month
    else:
        request.session["recipe_usage"] = {"date": today.isoformat(), "count": recipes_used_today(request) + 1}


def limit_reached(request) -> dict | None:
    """Error payload when today's recipe allowance is used up, else None."""
    if not billing_enabled() or is_admin(request.user):
        return None
    from ui.i18n import gettext as _t
    if trial_ended(request.user):
        return {
            "error": _t("Your {n}-day free trial has ended. Choose Plus or Pro to keep making new recipes — your saved "
                        "recipes, lists and pantry are all still here.", n=settings.FREE_TRIAL_DAYS),
            "upgrade_url": "/billing/",
            "trial_ended": True,
        }
    plan = effective_plan(request.user)
    limit = PLANS[plan]["daily_recipes"]
    if recipes_used_today(request) < limit:
        return None
    if plan == "pro":
        message = _t("You've reached today's fair-use limit of {n} recipes. It resets tomorrow.", n=limit)
    elif not paid_plans_enabled():   # nothing to upgrade to yet
        return {"error": _t("You've used all {n} recipes for today. Come back tomorrow for more.", n=limit),
                "upgrade_url": ""}
    else:
        nxt = "plus" if plan == "free" else "pro"
        if plan == "free":
            message = _t("You've used all {n} recipes for today on your free trial. Upgrade to {next} for more, "
                         "or come back tomorrow.", n=limit, next=_t(PLANS[nxt]["name"]))
        else:
            message = _t("You've used all {n} recipes for today on the {plan} plan. Upgrade to {next} for more, "
                         "or come back tomorrow.", n=limit, plan=_t(PLANS[plan]["name"]), next=_t(PLANS[nxt]["name"]))
    return {"error": message, "upgrade_url": "/billing/" if plan != "pro" else ""}
