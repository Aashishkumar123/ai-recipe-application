"""Stripe: Checkout to subscribe, the Customer Portal to manage, and keeping Subscription rows in sync."""
from datetime import datetime, timezone as dt_timezone
from functools import lru_cache

import stripe
from django.conf import settings
from django.core.cache import cache
from loguru import logger

from .models import Subscription
from .plans import PAID_STATUSES

INTERVALS = {"monthly": "month", "yearly": "year"}


@lru_cache(maxsize=1)
def client() -> stripe.StripeClient:
    return stripe.StripeClient(settings.STRIPE_SECRET_KEY)


def price_id(plan: str, interval: str) -> str:
    """Stripe Price ID for plan ("plus"/"pro") and interval ("monthly"/"yearly"), or ""."""
    return getattr(settings, f"STRIPE_PRICE_{plan.upper()}_{interval.upper()}", "").strip() if interval in INTERVALS else ""


def plan_for_price(price: str) -> tuple[str, str] | None:
    """(plan, interval) for a Stripe Price ID we sell, else None."""
    for plan in ("plus", "pro"):
        for interval in INTERVALS:
            if price and price == price_id(plan, interval):
                return plan, INTERVALS[interval]
    return None


def price_setting(plan: str, interval: str) -> str:
    return f"STRIPE_PRICE_{plan.upper()}_{interval.upper()}"


def misconfigured_prices() -> list[str]:
    """Price settings that are empty or don't hold a Stripe Price ID ("price_…")."""
    return [price_setting(plan, interval) for plan in ("plus", "pro") for interval in INTERVALS
            if not price_id(plan, interval).startswith("price_")]


def price_display(plan: str, interval: str) -> str:
    """"$8 / month" from the Stripe Price (cached for an hour); "" if it can't be read."""
    pid = price_id(plan, interval)
    if not pid.startswith("price_"):
        if pid:
            logger.warning("{} should be a Stripe Price ID (price_…), got {!r}", price_setting(plan, interval), pid[:12])
        return ""
    from ui.i18n import gettext as _t
    per = _t("/ month") if interval == "monthly" else _t("/ year")   # in the viewer's language; the amount is cached
    key = f"stripe-price-amount:{pid}"
    cached = cache.get(key)
    if cached is not None:
        return f"{cached} {per}" if cached else ""
    try:
        price = client().v1.prices.retrieve(pid)
        amount = (price.unit_amount or 0) / 100
        symbol = {"usd": "$", "eur": "€", "gbp": "£", "inr": "₹"}.get(price.currency, price.currency.upper() + " ")
        text = f"{symbol}{amount:,.2f}".replace(".00", "")
    except stripe.StripeError:
        logger.exception("stripe price lookup failed | price={}", pid)
        cache.set(key, "", 60)   # retry soon rather than hiding the price for an hour
        return ""
    cache.set(key, text, 3600)
    return f"{text} {per}"


def _subscription_for(user) -> Subscription:
    sub, _ = Subscription.objects.get_or_create(user=user)
    return sub


def _ensure_customer(user) -> str:
    sub = _subscription_for(user)
    if not sub.stripe_customer_id:
        customer = client().v1.customers.create(params={
            "email": user.email, "name": user.name or "", "metadata": {"user_id": str(user.pk)},
        })
        sub.stripe_customer_id = customer.id
        sub.save(update_fields=["stripe_customer_id", "updated_at"])
    return sub.stripe_customer_id


def has_paid_subscription(user) -> bool:
    sub = getattr(user, "subscription", None)
    return bool(sub and sub.stripe_subscription_id and sub.status in PAID_STATUSES)


def checkout_url(user, plan: str, interval: str, success_url: str, cancel_url: str) -> str:
    """Hosted Checkout page for a new subscription. Existing subscribers change plans in the Portal."""
    if has_paid_subscription(user):
        return portal_url(user, cancel_url)
    session = client().v1.checkout.sessions.create(params={
        "mode": "subscription",
        "customer": _ensure_customer(user),
        "client_reference_id": str(user.pk),
        "line_items": [{"price": price_id(plan, interval), "quantity": 1}],
        "subscription_data": {"metadata": {"user_id": str(user.pk)}},
        "allow_promotion_codes": True,
        "success_url": success_url,
        "cancel_url": cancel_url,
    })
    return session.url


def portal_url(user, return_url: str) -> str:
    session = client().v1.billing_portal.sessions.create(params={
        "customer": _ensure_customer(user), "return_url": return_url,
    })
    return session.url


def sync_subscription(stripe_sub) -> Subscription | None:
    """Copy a Stripe Subscription onto our row (found by customer ID). Safe to call repeatedly."""
    sub = Subscription.objects.filter(stripe_customer_id=stripe_sub.customer).first()
    if sub is None:
        logger.warning("stripe subscription for unknown customer | customer={}", stripe_sub.customer)
        return None
    item = stripe_sub["items"].data[0] if stripe_sub["items"].data else None
    mapped = plan_for_price(item.price.id) if item else None
    if mapped is None:
        logger.warning("stripe subscription with an unknown price | sub={}", stripe_sub.id)
    plan, interval = mapped or (sub.plan, sub.interval)
    # Since Stripe API 2025-03-31 the billing period lives on the subscription item
    period_end = getattr(item, "current_period_end", None) if item else None
    sub.plan = plan
    sub.interval = interval
    sub.status = stripe_sub.status
    sub.stripe_subscription_id = stripe_sub.id
    sub.cancel_at_period_end = bool(stripe_sub.cancel_at_period_end)
    sub.current_period_end = datetime.fromtimestamp(period_end, tz=dt_timezone.utc) if period_end else None
    sub.save()
    logger.info("subscription synced | user={} plan={} status={}", sub.user_id, sub.plan, sub.status)
    return sub


def sync_checkout_session(session_id: str) -> Subscription | None:
    """After Checkout returns: pull the new subscription right away instead of waiting for the webhook."""
    session = client().v1.checkout.sessions.retrieve(session_id, params={"expand": ["subscription"]})
    if session.subscription and not isinstance(session.subscription, str):
        return sync_subscription(session.subscription)
    return None


def handle_event(event) -> None:
    kind = event.type
    obj = event.data.object
    if kind == "checkout.session.completed" and obj.mode == "subscription" and obj.subscription:
        sync_subscription(client().v1.subscriptions.retrieve(obj.subscription))
    elif kind in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
        sync_subscription(obj)
    elif kind == "invoice.payment_failed":
        sub = Subscription.objects.filter(stripe_customer_id=obj.customer).select_related("user").first()
        if sub:
            from django.utils import translation

            from authentication.models import Notification
            from ui.i18n import gettext as _t, user_code
            with translation.override(user_code(sub.user)):
                Notification.objects.create(
                    user=sub.user, type="system", title=_t("Your payment didn't go through"),
                    body=_t("Update your card to keep your plan — Stripe will retry automatically."), link="/billing/",
                )


def credit_plus_month(user, description: str) -> int:
    """Put one month of Plus (the monthly price) on the customer's Stripe balance; Stripe takes it off
    their next invoice. Returns the amount in the smallest currency unit. Raises stripe.StripeError."""
    sub = _subscription_for(user)
    price = client().v1.prices.retrieve(price_id("plus", "monthly"))
    amount = int(price.unit_amount or 0)
    if amount <= 0:
        raise ValueError("The Plus monthly price has no amount")
    client().v1.customers.balance_transactions.create(sub.stripe_customer_id, params={
        "amount": -amount, "currency": price.currency, "description": description,
        "metadata": {"user_id": str(user.pk), "reason": "referral"},
    })
    logger.info("referral credit | user={} amount={} {}", user.pk, amount, price.currency)
    return amount
