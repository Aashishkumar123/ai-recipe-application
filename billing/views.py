import json

import stripe
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_http_methods
from loguru import logger

from . import services
from .plans import PLANS, billing_enabled, daily_limit, effective_plan, paid_plans_enabled, recipes_used_today
from ui.i18n import gettext as _t


def plan_cards() -> list[dict]:
    """Each plan with its prices from Stripe and whether it can be bought (pricing page, welcome setup)."""
    plans = []
    for key, info in PLANS.items():
        coming_soon = key != "free" and not paid_plans_enabled()
        if key == "free" and not paid_plans_enabled():   # no trial while Plus / Pro are coming soon
            info = {**info, "name": "Free",
                    "features": [_t("{n} recipes a day", n=info["daily_recipes"]), *info["features"][1:]]}
        plans.append({
            "key": key, **info,
            "prices": {interval: services.price_display(key, interval) if key != "free" and billing_enabled() else ""
                       for interval in ("monthly", "yearly")},
            "purchasable": key != "free" and not coming_soon
                           and all(services.price_id(key, i).startswith("price_") for i in ("monthly", "yearly")),
            "coming_soon": coming_soon,
        })
    return plans


@require_GET
def pricing(request):
    plan = effective_plan(request.user)
    sub = getattr(request.user, "subscription", None) if request.user.is_authenticated else None
    # On Plus only because of a referral month: show the end date and let them subscribe to keep it
    reward_until = sub.reward_until if sub and sub.reward_until and sub.reward_until > timezone.now() else None
    reward_only = bool(reward_until and plan == "plus" and not sub.comp_plan
                       and not services.has_paid_subscription(request.user))
    return render(request, "billing.html", {
        "plans": plan_cards(),
        "current_plan": plan,
        "subscription": sub,
        "billing_enabled": billing_enabled(),
        "paid_plans_enabled": paid_plans_enabled(),
        "used_today": recipes_used_today(request),
        "daily_limit": daily_limit(request.user),
        "upgraded": request.GET.get("upgraded") == "1",
        "reward_until": reward_until,
        "reward_only": reward_only,
        # Setup problems, shown to staff only
        "setup_issues": _setup_issues() if billing_enabled() and request.user.is_staff else [],
    })


def _setup_issues() -> list[str]:
    issues = [f"{name} must be a Stripe Price ID (starts with price_)" for name in services.misconfigured_prices()]
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret.startswith("whsec_"):
        issues.append("STRIPE_WEBHOOK_SECRET must be a webhook signing secret (starts with whsec_)")
    return issues


def _json(request):
    try:
        return json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None


@login_required
@csrf_protect
@require_http_methods(["POST"])
def checkout(request):
    data = _json(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    if not billing_enabled():
        return JsonResponse({"error": _t("Billing isn't set up yet.")}, status=400)
    if not paid_plans_enabled():
        return JsonResponse({"error": _t("Plus and Pro are coming soon.")}, status=403)
    plan, interval = data.get("plan"), data.get("interval")
    if plan not in ("plus", "pro") or not services.price_id(plan, interval or ""):
        return JsonResponse({"error": _t("That plan isn't available.")}, status=400)
    base = request.build_absolute_uri("/billing/")
    try:
        url = services.checkout_url(
            request.user, plan, interval,
            success_url=f"{base}success/?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=base,
        )
    except stripe.StripeError as exc:
        logger.exception("stripe checkout failed | user={}", request.user.pk)
        return JsonResponse({"error": _t("Couldn't start checkout: {reason}", reason=exc.user_message or _t("please try again."))}, status=502)
    return JsonResponse({"url": url})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def portal(request):
    if not billing_enabled():
        return JsonResponse({"error": _t("Billing isn't set up yet.")}, status=400)
    try:
        url = services.portal_url(request.user, request.build_absolute_uri("/billing/"))
    except stripe.StripeError as exc:
        logger.exception("stripe portal failed | user={}", request.user.pk)
        return JsonResponse({"error": _t("Couldn't open billing: {reason}", reason=exc.user_message or _t("please try again."))}, status=502)
    return JsonResponse({"url": url})


@login_required
@require_GET
def success(request):
    session_id = request.GET.get("session_id", "")
    if billing_enabled() and session_id.startswith("cs_"):
        try:
            services.sync_checkout_session(session_id)
        except stripe.StripeError:
            # The webhook will catch up; the plan just shows a few seconds later
            logger.exception("stripe checkout sync failed | session={}", session_id)
    return redirect("/billing/?upgraded=1")


@csrf_exempt   # Stripe signs the request instead
@require_http_methods(["POST"])
def webhook(request):
    try:
        event = services.client().construct_event(
            request.body, request.headers.get("Stripe-Signature"), settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError):
        logger.warning("stripe webhook rejected (bad payload or signature)")
        return HttpResponse(status=400)
    try:
        services.handle_event(event)
    except stripe.StripeError:
        logger.exception("stripe webhook handling failed | event={}", event.id)
        return HttpResponse(status=500)   # Stripe retries
    return HttpResponse(status=200)


# ── Referrals ─────────────────────────────────────────────────

@require_GET
def invite_landing(request, code):
    """/invite/<code>/: remember who invited this visitor, then send them to the app to sign in."""
    from .referrals import SESSION_KEY, referrer_for_code

    referrer = referrer_for_code(code)
    if referrer and not request.user.is_authenticated:
        request.session[SESSION_KEY] = code.lower()
    return redirect("/chat/")


@login_required
@require_GET
def invite(request):
    """The signed-in user's invite link and how their referrals are going."""
    from .referrals import MAX_EARNED, REWARD_DAYS, invite_url, summary

    return render(request, "invite.html", {
        "invite_link": invite_url(request, request.user),
        "referrals": summary(request.user),
        "reward_days": REWARD_DAYS,
        "max_earned": MAX_EARNED,
        "paid_via_stripe": services.has_paid_subscription(request.user),
    })
