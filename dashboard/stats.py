"""Numbers for the staff dashboard (/dashboard/). Staff and superuser accounts are left out everywhere,
so testing the app doesn't skew the figures."""

from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from authentication.models import User
from billing.models import DailyUsage, Subscription
from billing.plans import PAID_STATUSES, billing_enabled, paid_plans_enabled
from cookbook.models import CookEvent, SavedRecipe, dish_key

PERIODS = (7, 30, 90)
DEFAULT_PERIOD = 30
TOP_DISHES = 10
COHORT_WEEKS = 8


def customers():
    return User.objects.filter(is_staff=False, is_superuser=False)


def _change(current: int, previous: int) -> dict | None:
    """Change against the previous period of the same length; None when there's nothing to compare."""
    if not previous:
        return None
    pct = round((current - previous) / previous * 100)
    return {"pct": abs(pct), "up": pct > 0, "flat": pct == 0}


def _series(counts: dict, start, days: int) -> dict:
    """{date: n} → a day-by-day series with zeros filled in, plus what the chart template needs."""
    points = [{"date": start + timedelta(days=i), "value": counts.get(start + timedelta(days=i), 0)} for i in range(days)]
    peak = max((p["value"] for p in points), default=0)
    top = _nice_ceiling(peak)
    for p in points:
        p["pct"] = round(p["value"] / top * 100, 1) if top else 0
    return {"points": points, "total": sum(p["value"] for p in points), "peak": peak,
            "axis": [top, top // 2 if top % 2 == 0 else round(top / 2, 1), 0]}


def _nice_ceiling(n: int) -> int:
    """Round an axis maximum up to a clean number: 7 → 8, 23 → 25, 51 → 60, 340 → 400."""
    if n <= 4:
        return 4 if n else 0
    magnitude = 10 ** (len(str(n)) - 1)
    for step in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        top = int(step * magnitude)
        if top >= n:
            return top
    return n


def signups(start, end) -> dict:
    rows = (customers().filter(date_joined__date__gte=start, date_joined__date__lte=end)
            .annotate(day=TruncDate("date_joined")).values("day").annotate(n=Count("id")))
    return {r["day"]: r["n"] for r in rows}


def recipes(start, end) -> dict:
    rows = (DailyUsage.objects.filter(date__gte=start, date__lte=end, user__is_staff=False, user__is_superuser=False)
            .values("date").annotate(n=Sum("recipes")))
    return {r["date"]: r["n"] for r in rows}


def active_cooks(start, end) -> int:
    return (DailyUsage.objects.filter(date__gte=start, date__lte=end, recipes__gt=0,
                                      user__is_staff=False, user__is_superuser=False)
            .values("user").distinct().count())


def paying_subscriptions():
    """Paid through Stripe right now (comped plans don't count as conversions)."""
    return Subscription.objects.filter(status__in=PAID_STATUSES, plan__in=("plus", "pro"), comp_plan="",
                                       user__is_staff=False, user__is_superuser=False)


def conversion(today) -> dict:
    total = customers().count()
    paying = paying_subscriptions()
    paid = paying.count()
    trial_cutoff = timezone.now() - timedelta(days=settings.FREE_TRIAL_DAYS)
    paying_ids = paying.values("user_id")
    comped = Subscription.objects.exclude(comp_plan="").filter(user__is_staff=False, user__is_superuser=False)
    unpaid = customers().exclude(id__in=paying_ids).exclude(id__in=comped.values("user_id"))
    # Free Plus from referrals (billing/referrals.py), not paying yet
    rewarded_ids = Subscription.objects.filter(reward_until__gt=timezone.now()).values("user_id")
    on_reward = unpaid.filter(id__in=rewarded_ids)
    unpaid = unpaid.exclude(id__in=rewarded_ids)

    plans = Counter((s["plan"], s["interval"] or "month") for s in paying.values("plan", "interval"))
    breakdown = [{"label": f"{plan.title()} · {'yearly' if interval == 'year' else 'monthly'}", "count": n}
                 for (plan, interval), n in sorted(plans.items(), key=lambda kv: -kv[1])]

    # Signup cohorts by week (Monday start): of the people who joined that week, how many pay now
    this_monday = today - timedelta(days=today.weekday())
    first = this_monday - timedelta(weeks=COHORT_WEEKS - 1)
    joined = Counter()
    converted = Counter()
    paying_set = set(paying.values_list("user_id", flat=True))
    for user_id, joined_at in customers().filter(date_joined__date__gte=first).values_list("id", "date_joined"):
        day = timezone.localdate(joined_at)
        week = day - timedelta(days=day.weekday())
        joined[week] += 1
        converted[week] += user_id in paying_set
    cohorts = []
    for i in range(COHORT_WEEKS):
        week = first + timedelta(weeks=i)
        n, c = joined[week], converted[week]
        cohorts.append({"week": week, "signups": n, "paid": c, "rate": round(c / n * 100) if n else None})

    return {
        "billing_enabled": billing_enabled(),
        "customers": total,
        "paid": paid,
        "rate": round(paid / total * 100, 1) if total else 0,
        "breakdown": breakdown,
        "comped": comped.count(),
        "on_reward": on_reward.count(),
        "on_trial": unpaid.filter(trial_started_at__gt=trial_cutoff).count(),
        "trial_ended": unpaid.filter(trial_started_at__lte=trial_cutoff).count(),
        "cohorts": list(reversed(cohorts)),   # newest first
        "trial_days": settings.FREE_TRIAL_DAYS,
        "unpaid": unpaid.count(),
        "has_trial": paid_plans_enabled(),   # no trial while Plus / Pro are "Coming soon"
    }


def _display_name(spellings: Counter) -> str:
    """The most used spelling; on a tie, the neatest one ("Pad Thai" over "pad thai!")."""
    def score(item):
        text, n = item
        return (n, sum(ch.isupper() for ch in text), -sum(not (ch.isalnum() or ch.isspace()) for ch in text))
    return max(spellings.items(), key=score)[0]


def _ranked(rows, limit=TOP_DISHES) -> list[dict]:
    """rows: (title, key, user_id) → top dishes by count, each named by its most common spelling."""
    counts, names, people = Counter(), {}, {}
    for title, key, user_id in rows:
        counts[key] += 1
        names.setdefault(key, Counter())[title] += 1
        people.setdefault(key, set()).add(user_id)
    top = counts.most_common(limit)
    peak = top[0][1] if top else 0
    return [{"name": _display_name(names[key]), "count": n, "people": len(people[key]),
             "pct": round(n / peak * 100, 1) if peak else 0} for key, n in top]


def most_cooked(start, end) -> list[dict]:
    rows = (CookEvent.objects.filter(created_at__date__gte=start, created_at__date__lte=end,
                                     user__is_staff=False, user__is_superuser=False)
            .values_list("title", "dish_key", "user_id"))
    return _ranked(rows)


def most_saved(start, end) -> list[dict]:
    rows = (SavedRecipe.objects.filter(created_at__date__gte=start, created_at__date__lte=end, kind="recipe",
                                       user__is_staff=False, user__is_superuser=False)
            .values_list("title", "user_id"))
    return _ranked((title, dish_key(title), user_id) for title, user_id in rows)


def overview(days: int) -> dict:
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    prev_end, prev_start = start - timedelta(days=1), start - timedelta(days=days)

    signup_series = _series(signups(start, today), start, days)
    recipe_series = _series(recipes(start, today), start, days)
    prev_signups = sum(signups(prev_start, prev_end).values())
    prev_recipes = sum(recipes(prev_start, prev_end).values())
    cooks = active_cooks(start, today)
    per_cook = round(recipe_series["total"] / cooks, 1) if cooks else 0

    return {
        "days": days,
        "periods": PERIODS,
        "start": start,
        "today": today,
        "signups": {**signup_series, "change": _change(signup_series["total"], prev_signups)},
        "recipes": {**recipe_series, "change": _change(recipe_series["total"], prev_recipes)},
        "active_cooks": {"value": cooks, "change": _change(cooks, active_cooks(prev_start, prev_end)),
                         "note": f"{per_cook:g} recipes each on average" if cooks else "made a recipe"},
        "conversion": conversion(today),
        "most_cooked": most_cooked(start, today),
        "most_saved": most_saved(start, today),
    }
