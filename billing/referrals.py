"""Referral rewards: give a friend a free month of Plus, get one yourself.

- Everyone has an invite link, /invite/<code>/. Opening it while signed out remembers the code in the session.
- The friend gets a month of Plus when they first sign in (new accounts only), however they sign in.
- The referrer gets theirs once the friend makes their first recipe, up to MAX_EARNED months in total.
- A month of Plus extends Subscription.reward_until by REWARD_DAYS (months stack). Someone already paying
  through Stripe gets the Plus monthly price as Stripe credit instead, which comes off their next invoice.
"""
import secrets
from datetime import timedelta

import stripe
from django.db import IntegrityError, transaction
from django.utils import timezone
from loguru import logger

from .models import Referral, ReferralCode, Subscription
from .plans import billing_enabled

REWARD_DAYS = 30
MAX_EARNED = 12
NEW_ACCOUNT_HOURS = 24      # a friend's account must be this new to count as a referral
SESSION_KEY = "referral_code"
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no 0/o, 1/l/i
CODE_LENGTH = 8
EARNED = ("plus_month", "stripe_credit")


def code_for(user) -> str:
    existing = ReferralCode.objects.filter(user=user).values_list("code", flat=True).first()
    if existing:
        return existing
    for _ in range(5):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        try:
            with transaction.atomic():
                return ReferralCode.objects.create(user=user, code=code).code
        except IntegrityError:   # code taken, or a parallel request just made this user's code
            existing = ReferralCode.objects.filter(user=user).values_list("code", flat=True).first()
            if existing:
                return existing
    raise RuntimeError("Couldn't create a referral code")


def invite_url(request, user) -> str:
    return request.build_absolute_uri(f"/invite/{code_for(user)}/")


def referrer_for_code(code: str):
    row = ReferralCode.objects.select_related("user").filter(code=(code or "").strip().lower()).first()
    return row.user if row and row.user.is_active else None


def display_name(user) -> str:
    """How a referrer is named to their friend (never their email)."""
    return (user.name or "").strip().split(" ")[0] or "A friend"


# ── Rewards ───────────────────────────────────────────────────

def grant_month(user, description: str) -> str:
    """Give `user` one month of Plus. Returns "stripe_credit" or "plus_month"."""
    from .services import credit_plus_month, has_paid_subscription

    if billing_enabled() and has_paid_subscription(user) and not user.subscription.comp_plan:
        try:
            credit_plus_month(user, description)
            return "stripe_credit"
        except (stripe.StripeError, ValueError):
            logger.exception("referral credit failed, giving free Plus time instead | user={}", user.pk)
    sub, _ = Subscription.objects.get_or_create(user=user)
    now = timezone.now()
    start = sub.reward_until if sub.reward_until and sub.reward_until > now else now
    sub.reward_until = start + timedelta(days=REWARD_DAYS)
    sub.save(update_fields=["reward_until", "updated_at"])
    return "plus_month"


def _notify(user, title, body, **values):
    """title/body are English keys, translated into the recipient's language; {reward} = _reward_text."""
    from django.utils import translation

    from authentication.models import Notification
    from ui.i18n import gettext as _t, user_code
    with translation.override(user_code(user)):
        if "kind" in values:
            values["reward"] = _reward_text(user, values.pop("kind"))
        Notification.objects.create(user=user, type="system", title=_t(title, **values), body=_t(body, **values),
                                    link="/billing/invite/")


def _reward_text(user, kind: str) -> str:
    from django.utils.formats import date_format

    from ui.i18n import gettext as _t
    if kind == "stripe_credit":
        return _t("A month of Plus has been credited to your subscription. It comes off your next bill.")
    until = Subscription.objects.get(user=user).reward_until   # fresh: grant_month saved a different instance
    return _t("You have Plus free until {date}.", date=date_format(until, "DATE_FORMAT"))


def claim(request, user) -> Referral | None:
    """On sign-in: if this new account came through an invite link, record it and give the friend their month."""
    session = getattr(request, "session", None)
    code = session.pop(SESSION_KEY, None) if session is not None else None
    if not code:
        return None
    referrer = referrer_for_code(code)
    if referrer is None or referrer.pk == user.pk or user.is_staff or user.is_superuser:
        return None
    if user.date_joined < timezone.now() - timedelta(hours=NEW_ACCOUNT_HOURS):
        return None   # existing accounts can't be referred
    if user.daily_usage.exists() or Referral.objects.filter(friend=user).exists():
        return None
    try:
        with transaction.atomic():
            referral = Referral.objects.create(referrer=referrer, friend=user)
    except IntegrityError:
        return None
    kind = grant_month(user, f"Referral reward: joined through {referrer.email}")
    _notify(user, "🎁 A free month of Plus is yours", "{name} invited you to Recipe Chef. {reward}",
            name=display_name(referrer), kind=kind)
    logger.info("referral claimed | referrer={} friend={}", referrer.pk, user.pk)
    return referral


def qualify(user) -> None:
    """After a recipe: the first one a referred friend makes earns their referrer a month (up to the cap)."""
    referral = Referral.objects.filter(friend=user, qualified_at__isnull=True).select_related("referrer").first()
    if referral is None:
        return
    # Only one request may reward this referral
    if not Referral.objects.filter(pk=referral.pk, qualified_at__isnull=True).update(qualified_at=timezone.now()):
        return
    referrer = referral.referrer
    friend_name = display_name(user)
    if Referral.objects.filter(referrer=referrer, referrer_reward__in=EARNED).count() >= MAX_EARNED:
        Referral.objects.filter(pk=referral.pk).update(referrer_reward="capped")
        _notify(referrer, "{name} made their first recipe",
                "Thanks for spreading the word! You've already earned the maximum of {n} free months.",
                name=friend_name, n=MAX_EARNED)
        return
    kind = grant_month(referrer, f"Referral reward: {user.email} made their first recipe")
    Referral.objects.filter(pk=referral.pk).update(referrer_reward=kind)
    _notify(referrer, "🎉 You've earned a free month of Plus", "{name} made their first recipe. {reward}",
            name=friend_name, kind=kind)
    logger.info("referral qualified | referrer={} friend={} reward={}", referrer.pk, user.pk, kind)


def summary(user) -> dict:
    made = Referral.objects.filter(referrer=user)
    earned = made.filter(referrer_reward__in=EARNED).count()
    sub = getattr(user, "subscription", None)
    until = sub.reward_until if sub and sub.reward_until and sub.reward_until > timezone.now() else None
    return {
        "joined": made.count(),
        "waiting": made.filter(qualified_at__isnull=True).count(),
        "earned": earned,
        "max": MAX_EARNED,
        "left": max(0, MAX_EARNED - earned),
        "capped": earned >= MAX_EARNED,
        "reward_until": until,
        "credited": made.filter(referrer_reward="stripe_credit").count(),
        "was_referred": Referral.objects.filter(friend=user).exists(),
    }
