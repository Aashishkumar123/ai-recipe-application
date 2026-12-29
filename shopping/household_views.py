"""Pages and actions for household sharing (/household/). The rules live in shopping/household.py."""
from datetime import timedelta

from django.utils import timezone
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from billing.plans import can, upgrade_message

from . import household as hh
from .views import json_post
from ui.i18n import gettext as _t

SESSION_KEY = "household_invite"


def _join_url(request, household) -> str:
    return request.build_absolute_uri(f"/household/join/{household.invite_code}/")


def _picture(user) -> str:
    """Their uploaded photo, or "" for the stock avatar (seats show coloured initials instead)."""
    picture = user.profile_picture
    return picture.url if picture and "default.png" not in str(picture) else ""


def _seats(household, viewer) -> list[dict]:
    """Everyone in joining order (seat colour = position), then the empty seats up to MAX_MEMBERS."""
    seats = [{"user_id": m.user_id, "name": m.user.name or hh.first_name(m.user), "short": hh.first_name(m.user),
              "initial": hh.first_name(m.user)[:1].upper(), "picture": _picture(m.user),
              "is_owner": m.user_id == household.owner_id, "me": m.user_id == viewer.pk,
              "joined_at": m.joined_at, "colour": i % hh.MAX_MEMBERS}
             for i, m in enumerate(household.members.select_related("user"))]
    return seats + [{"empty": True, "colour": i} for i in range(len(seats), hh.MAX_MEMBERS)]


@login_required
@require_GET
def household_page(request):
    household = hh.household_of(request.user)
    context = {"household": household, "can_create": can(request.user, "household"), "max_members": hh.MAX_MEMBERS}
    if household:
        seats = _seats(household, request.user)
        members = [s for s in seats if not s.get("empty")]
        shared_lists = list(household.lists.order_by("-updated_at").values_list("name", flat=True))
        pantry = household.pantry_items.all()
        context.update({
            "summary": hh.summary(request.user, household),
            "seats": seats,
            "members": members,
            "is_owner": household.owner_id == request.user.pk,
            "join_link": _join_url(request, household),
            "full": len(members) >= hh.MAX_MEMBERS,
            "seats_left": hh.MAX_MEMBERS - len(members),
            "shared_lists": shared_lists[:3],
            "shared_lists_count": len(shared_lists),
            "pantry_count": pantry.count(),
            "pantry_soon": pantry.filter(expires_on__lte=timezone.localdate() + timedelta(days=2)).count(),
            "next_owner": members[1]["short"] if len(members) > 1 and members[0]["is_owner"] else "",
        })
    else:
        me = {"initial": hh.first_name(request.user)[:1].upper(), "picture": _picture(request.user), "colour": 0,
              "short": "You", "me": True}
        context["default_name"] = hh.default_name(request.user)
        context["seats"] = [me] + [{"empty": True, "colour": i} for i in range(1, hh.MAX_MEMBERS)]
    return render(request, "household.html", context)


def join_page(request, code):
    """/household/join/<code>/: who's inviting, and a button to join (or to sign in first)."""
    household = hh.household_for_code(code)
    if household is None:
        request.session.pop(SESSION_KEY, None)
        return render(request, "household_join.html", {"invalid": True}, status=404)
    if not request.user.is_authenticated:
        request.session[SESSION_KEY] = household.invite_code   # survives signing in (the banner points back here)
    current = hh.household_of(request.user)
    seats = _seats(household, request.user) if request.user.is_authenticated else _seats(household, household.owner)
    for seat in seats:
        seat["me"] = False
    first_empty = next((s for s in seats if s.get("empty")), None)
    if first_empty:
        first_empty["yours"] = True
    return render(request, "household_join.html", {
        "seats": seats,
        "invite": household,
        "owner_name": hh.first_name(household.owner),
        "member_count": household.members.count(),
        "full": household.members.count() >= hh.MAX_MEMBERS,
        "already_member": current is not None and current.pk == household.pk,
        "other_household": current if current is not None and current.pk != household.pk else None,
        "paused": not hh.sharing_on(household),
        "max_members": hh.MAX_MEMBERS,
    })


def _error(exc, status=400):
    return JsonResponse({"error": _t(str(exc))}, status=status)


@json_post
def create(request, data):
    if not can(request.user, "household"):
        return JsonResponse(upgrade_message("household"), status=402)
    try:
        hh.create(request.user, data.get("name", ""))
    except hh.HouseholdError as exc:
        return _error(exc)
    return JsonResponse({"ok": True})


@json_post
def join(request, data, code):
    household = hh.household_for_code(code)
    if household is None:
        return _error("This invite link doesn't work any more. Ask for a new one.", status=404)
    try:
        hh.join(request.user, household)
    except hh.HouseholdError as exc:
        return _error(exc)
    request.session.pop(SESSION_KEY, None)
    return JsonResponse({"ok": True, "redirect": "/household/"})


@json_post
def decline(request, data):
    request.session.pop(SESSION_KEY, None)
    return JsonResponse({"ok": True})


@json_post
def rename(request, data):
    try:
        hh.rename(request.user, data.get("name", ""))
    except hh.HouseholdError as exc:
        return _error(exc)
    return JsonResponse({"ok": True})


@json_post
def reset_link(request, data):
    try:
        household = hh.reset_link(request.user)
    except hh.HouseholdError as exc:
        return _error(exc)
    return JsonResponse({"ok": True, "join_link": _join_url(request, household)})


@json_post
def remove_member(request, data, user_id):
    member = get_user_model().objects.filter(pk=user_id).first()
    if member is None:
        return _error("They're not in your household.", status=404)
    try:
        hh.remove(request.user, member)
    except hh.HouseholdError as exc:
        return _error(exc, status=403)
    return JsonResponse({"ok": True})


@json_post
def leave(request, data):
    hh.leave(request.user)
    return JsonResponse({"ok": True})


@json_post
def delete(request, data):
    try:
        hh.dissolve(request.user)
    except hh.HouseholdError as exc:
        return _error(exc, status=403)
    return JsonResponse({"ok": True})


def pending_invite(request):
    """For the context processor: an invite opened before signing in, still waiting for an answer."""
    code = request.session.get(SESSION_KEY)
    if not code or not request.user.is_authenticated:
        return None
    household = hh.household_for_code(code)
    current = hh.household_of(request.user)
    if household is None or (current is not None and current.pk == household.pk):
        request.session.pop(SESSION_KEY, None)
        return None
    return {"name": household.name, "owner_name": hh.first_name(household.owner), "url": f"/household/join/{code}/"}
