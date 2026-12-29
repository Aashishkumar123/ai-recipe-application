import json
from datetime import date, timedelta
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from billing.plans import requires_feature

from .aisles import AISLES, aisle_options, classify
from .expiry import estimated_date
from . import household as hh
from .models import PantryItem, ShoppingItem, ShoppingList, first_name
from .pantry import MAX_QUANTITY, add_quantities, split_quantity
from .usage import preview as usage_preview
from .services import ShoppingListError, classify_aisles, clean_meal_plan, meal_plan_shopping_items
from ui.i18n import gettext as _t

MAX_NAME = 100
MAX_ITEM = 300
MAX_ITEMS_PER_ADD = 200
MAX_LISTS = 100


def json_post(view):
    """login + CSRF + POST, with the parsed JSON body passed as `data`."""
    @login_required
    @csrf_protect
    @require_http_methods(["POST"])
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            data = json.loads(request.body or b"{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": _t("Invalid JSON")}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({"error": _t("Invalid JSON")}, status=400)
        return view(request, data, *args, **kwargs)
    return wrapper


def _clean_name(value) -> str:
    return " ".join(str(value or "").split())[:MAX_NAME]


def _clean_items(values) -> list[str]:
    if not isinstance(values, list):
        return []
    items = [" ".join(str(v).split())[:MAX_ITEM] for v in values]
    return [i for i in items if i][:MAX_ITEMS_PER_ADD]


def _get_list(request, list_id):
    return get_object_or_404(hh.lists_for(request.user), id=list_id)


def _get_item(request, item_id):
    return get_object_or_404(ShoppingItem, id=item_id, shopping_list__in=hh.lists_for(request.user))


def _household_payload(user) -> dict:
    return {"household": hh.summary(user)}


def _add_items(shopping_list, texts, user=None) -> tuple[int, int]:
    """Append items, skipping ones already on the list and not yet checked off. Returns (added, skipped)."""
    existing = {t.lower() for t in shopping_list.items.filter(checked=False).values_list("text", flat=True)}
    start = (shopping_list.items.aggregate(m=Max("position"))["m"] or 0) + 1
    new = []
    for text in texts:
        if text.lower() in existing:
            continue
        existing.add(text.lower())
        new.append(ShoppingItem(shopping_list=shopping_list, text=text, aisle=classify(text), position=start + len(new), added_by=user))
    ShoppingItem.objects.bulk_create(new)
    shopping_list.save(update_fields=["updated_at"])
    return len(new), len(texts) - len(new)


def _list_response(request, shopping_list, **extra):
    shopping_list.refresh_from_db()
    return JsonResponse({"ok": True, "list": shopping_list.to_dict(viewer=request.user), **extra})


@login_required
@require_http_methods(["GET"])
def lists(request):
    qs = hh.lists_for(request.user).select_related("user").prefetch_related("items__added_by")
    return JsonResponse({"lists": [sl.to_dict(viewer=request.user) for sl in qs], "aisles": aisle_options(),
                         **_household_payload(request.user)})


@login_required
@require_http_methods(["GET"])
def sync(request):
    """Polled by the sidebar for live updates: the household's version (it changes on every shared edit)."""
    household = hh.household_of(request.user)
    return JsonResponse({"household": hh.summary(request.user, household) if household else None})


@json_post
def create_list(request, data):
    name = _clean_name(data.get("name")) or "Shopping list"
    if hh.lists_for(request.user).count() >= MAX_LISTS:
        return JsonResponse({"error": _t("You can have up to {n} lists.", n=MAX_LISTS)}, status=400)
    # In a household, new lists are shared straight away (the menu can make one private)
    household = hh.active_household(request.user) if data.get("shared", True) else None
    shopping_list = ShoppingList.objects.create(user=request.user, name=name, household=household)
    added, skipped = _add_items(shopping_list, _clean_items(data.get("items")), user=request.user)
    return _list_response(request, shopping_list, added=added, skipped=skipped)


@json_post
def update_list(request, data, list_id):
    """Rename a list and/or switch its aisle view."""
    shopping_list = _get_list(request, list_id)
    fields = []
    if "name" in data:
        name = _clean_name(data.get("name"))
        if not name:
            return JsonResponse({"error": _t("Name can't be empty.")}, status=400)
        shopping_list.name = name
        fields.append("name")
    if "group_by_aisle" in data:
        shopping_list.group_by_aisle = bool(data["group_by_aisle"])
        fields.append("group_by_aisle")
    if "add_to_pantry" in data:
        shopping_list.add_to_pantry = bool(data["add_to_pantry"])
        fields.append("add_to_pantry")
    if "shared" in data and bool(data["shared"]) != (shopping_list.household_id is not None):
        try:
            hh.set_list_shared(request.user, shopping_list, bool(data["shared"]))
        except hh.HouseholdError as exc:
            return JsonResponse({"error": _t(str(exc))}, status=403)
    if fields:
        shopping_list.save(update_fields=[*fields, "updated_at"])
    return _list_response(request, shopping_list)


@json_post
@requires_feature("ai_planning")
def sort_aisles(request, data, list_id):
    """Sort the list's not-yet-placed items into aisles with one LLM call."""
    shopping_list = _get_list(request, list_id)
    pending = list(shopping_list.items.filter(aisle=""))
    if pending:
        try:
            aisles = classify_aisles([item.text for item in pending])
        except ShoppingListError as exc:
            return JsonResponse({"error": _t(str(exc))}, status=502)
        for item, aisle in zip(pending, aisles):
            item.aisle = aisle
        ShoppingItem.objects.bulk_update(pending, ["aisle"])
        shopping_list.save(update_fields=["updated_at"])   # bulk_update sends no signals; this tells the household
    return _list_response(request, shopping_list, sorted=len(pending))


@json_post
def delete_list(request, data, list_id):
    shopping_list = _get_list(request, list_id)
    if shopping_list.user_id != request.user.pk:
        return JsonResponse({"error": _t("Only {name} can delete this list.", name=first_name(shopping_list.user))}, status=403)
    shopping_list.delete()
    return JsonResponse({"ok": True})


@json_post
def add_items(request, data, list_id):
    shopping_list = _get_list(request, list_id)
    texts = _clean_items(data.get("items"))
    if not texts:
        return JsonResponse({"error": _t("Nothing to add.")}, status=400)
    added, skipped = _add_items(shopping_list, texts, user=request.user)
    return _list_response(request, shopping_list, added=added, skipped=skipped)


@json_post
def clear_checked(request, data, list_id):
    shopping_list = _get_list(request, list_id)
    shopping_list.items.filter(checked=True).delete()
    shopping_list.save(update_fields=["updated_at"])
    return _list_response(request, shopping_list)


@json_post
def update_item(request, data, item_id):
    item = _get_item(request, item_id)
    fields = []
    if "text" in data:
        text = " ".join(str(data["text"] or "").split())[:MAX_ITEM]
        if not text:
            return JsonResponse({"error": _t("Item can't be empty.")}, status=400)
        item.text = text
        fields.append("text")
        if "aisle" not in data:
            item.aisle = classify(text)   # re-sort after an edit; "" lets the AI place it
            fields.append("aisle")
    if "aisle" in data:
        if data["aisle"] not in AISLES:
            return JsonResponse({"error": _t("Unknown aisle.")}, status=400)
        item.aisle = data["aisle"]
        fields.append("aisle")
    pantry_change = None
    if "checked" in data:
        was_checked = item.checked
        item.checked = bool(data["checked"])
        fields.append("checked")
        if item.checked != was_checked and item.shopping_list.add_to_pantry:
            pantry_change = "add" if item.checked else "remove"
    if fields:
        item.save(update_fields=fields)
        item.shopping_list.save(update_fields=["updated_at"])
    pantry = None
    if pantry_change == "add":
        pantry = _add_to_pantry(request.user, [item.text], source=item)
    elif pantry_change == "remove":
        hh.pantry_for(request.user).filter(from_shopping_item=item).delete()
        pantry = "removed"
    return _list_response(request, item.shopping_list, pantry=pantry)


@json_post
def delete_item(request, data, item_id):
    item = _get_item(request, item_id)
    shopping_list = item.shopping_list
    item.delete()
    shopping_list.save(update_fields=["updated_at"])
    return _list_response(request, shopping_list)


@json_post
@requires_feature("ai_planning")
def meal_plan_items(request, data):
    """Build a merged shopping list for a meal plan's dishes (items only; the client picks the list)."""
    days = clean_meal_plan(data.get("days"))
    if not days:
        return JsonResponse({"error": _t("This meal plan has no dishes.")}, status=400)
    title = _clean_name(data.get("title")) or "Meal plan"
    servings = request.user.default_servings or 2
    language = request.session.get("language", "English")
    try:
        items = meal_plan_shopping_items(title, days, servings, language, user=request.user)
    except ShoppingListError as exc:
        return JsonResponse({"error": _t(str(exc))}, status=502)
    if not items:
        return JsonResponse({"error": _t("Couldn't find any ingredients for this plan.")}, status=502)
    return JsonResponse({"ok": True, "items": items, "servings": servings})


# ── Pantry ────────────────────────────────────────────────────

MAX_PANTRY = 500
PANTRY_SKIP_AISLES = {"household"}   # bin bags aren't something to cook with


def _add_to_pantry(user, texts, source=None, updated=None) -> list[str]:
    """Add items, keeping the quantity apart from the name. Something already there gets the amounts added
    together when they're in the same unit ("6 eggs" + "6 eggs" = 12); its name goes in `updated`.
    Different units are kept side by side ("500 g + 1 kg"). Returns the names added."""
    pantry_items = hh.pantry_for(user)
    household = hh.active_household(user)
    existing = {p.name.lower(): p for p in pantry_items}
    room = MAX_PANTRY - len(existing)
    added = []
    for text in texts:
        quantity, name = split_quantity(text)
        aisle = classify(name) or (source.aisle if source else "")
        if not name or aisle in PANTRY_SKIP_AISLES:
            continue
        item = existing.get(name.lower())
        if item:
            if item.quantity and quantity:
                # Different units can't be added up: keep both ("500 g + 1 kg")
                total = add_quantities(item.quantity, quantity) or f"{item.quantity} + {quantity}"
            else:
                total = item.quantity or quantity
            if total and total != item.quantity:
                item.quantity = total[:MAX_QUANTITY]
                item.save(update_fields=["quantity"])
                if updated is not None:
                    updated.append(item.name)
            continue
        if len(added) >= room:
            continue
        expires_on = estimated_date(name, aisle)   # perishables get a rough use-by date to start with
        existing[name.lower()] = PantryItem.objects.create(
            user=user, household=household, name=name, quantity=quantity, aisle=aisle, from_shopping_item=source,
            expires_on=expires_on, expiry_estimated=expires_on is not None)
        added.append(name)
    return added


def _pantry_response(user, **extra):
    items = [p.to_dict() for p in hh.pantry_for(user)]
    return JsonResponse({"ok": True, "items": items, "aisles": aisle_options(), **_household_payload(user), **extra})


@login_required
@require_http_methods(["GET"])
def pantry(request):
    return _pantry_response(request.user)


@json_post
def pantry_add(request, data):
    texts = _clean_items(data.get("items"))
    if not texts:
        return JsonResponse({"error": _t("Nothing to add.")}, status=400)
    updated = []
    added = _add_to_pantry(request.user, texts, updated=updated)
    return _pantry_response(request.user, added=added, updated=updated)


@json_post
def pantry_update(request, data, item_id):
    """Change an item's quantity ("" clears it)."""
    item = get_object_or_404(hh.pantry_for(request.user), id=item_id)
    if "quantity" in data:
        item.quantity = " ".join(str(data["quantity"] or "").split())[:MAX_QUANTITY]
        item.save(update_fields=["quantity"])
    return _pantry_response(request.user)


@json_post
def pantry_delete(request, data, item_id):
    get_object_or_404(hh.pantry_for(request.user), id=item_id).delete()
    return _pantry_response(request.user)


@json_post
def pantry_expiry(request, data, item_id):
    """Set (YYYY-MM-DD) or clear (null) an item's use-by date."""
    item = get_object_or_404(hh.pantry_for(request.user), id=item_id)
    value = data.get("expires_on")
    if value:
        try:
            expires_on = date.fromisoformat(str(value))
        except ValueError:
            return JsonResponse({"error": _t("That date isn't valid.")}, status=400)
        today = timezone.localdate()
        if not today - timedelta(days=365) <= expires_on <= today + timedelta(days=3650):
            return JsonResponse({"error": _t("That date is too far away.")}, status=400)
    else:
        expires_on = None
    item.expires_on, item.expiry_estimated, item.expiry_notified_on = expires_on, False, None
    item.save(update_fields=["expires_on", "expiry_estimated", "expiry_notified_on"])
    return _pantry_response(request.user)


@json_post
def pantry_use_preview(request, data):
    """What cooking a recipe would take out of the pantry. Changes nothing."""
    ingredients = [i for i in data.get("ingredients") or [] if isinstance(i, dict)][:100]
    if not ingredients:
        return JsonResponse({"error": _t("This recipe has no ingredients to check.")}, status=400)
    return JsonResponse({"ok": True, **usage_preview(hh.pantry_for(request.user), ingredients)})


@json_post
def pantry_use(request, data):
    """Apply the confirmed changes: [{"id", "action": "set" | "remove", "quantity"}]."""
    changes = [c for c in data.get("changes") or [] if isinstance(c, dict)][:200]
    items = {p.id: p for p in hh.pantry_for(request.user).filter(id__in=[c.get("id") for c in changes])}
    updated = removed = 0
    for change in changes:
        item = items.get(change.get("id"))
        if not item:
            continue
        if change.get("action") == "remove":
            item.delete()
            removed += 1
        elif change.get("action") == "set":
            item.quantity = " ".join(str(change.get("quantity") or "").split())[:MAX_QUANTITY]
            item.save(update_fields=["quantity"])
            updated += 1
    return _pantry_response(request.user, updated=updated, removed=removed)


@json_post
def pantry_clear(request, data):
    hh.pantry_for(request.user).delete()
    return _pantry_response(request.user)
