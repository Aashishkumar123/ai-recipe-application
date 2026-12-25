from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render

from .stats import DEFAULT_PERIOD, PERIODS, overview


@staff_member_required
def dashboard(request):
    """Signups, recipes per day, conversion to paid and the most-cooked dishes (staff only)."""
    try:
        days = int(request.GET.get("days", DEFAULT_PERIOD))
    except ValueError:
        days = DEFAULT_PERIOD
    if days not in PERIODS:
        days = DEFAULT_PERIOD
    return render(request, "dashboard.html", {"stats": overview(days)})
