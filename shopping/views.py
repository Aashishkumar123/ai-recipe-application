import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from billing.plans import requires_feature

from .aisles import AISLES, aisle_options, classify
from .models import PantryItem, ShoppingItem, ShoppingList
from .pantry import pantry_name
from .services import ShoppingListError, classify_aisles, clean_meal_plan, meal_plan_shopping_items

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
            return JsonResponse({"error": "Invalid JSON"}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({"error": "Invalid JSON"}, status=400)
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
    return get_object_or_404(ShoppingList, id=list_id, user=request.user)


def _get_item(request, item_id):
    return get_object_or_404(ShoppingItem, id=item_id, shopping_list__user=request.user)


def _add_items(shopping_list, texts) -> tuple[int, int]:
    """Append items, skipping ones already on the list and not yet checked off. Returns (added, skipped)."""
    existing = {t.lower() for t in shopping_list.items.filter(checked=False).values_list("text", flat=True)}
    start = (shopping_list.items.aggregate(m=Max("position"))["m"] or 0) + 1
    new = []
    for text in texts:
        if text.lower() in existing:
            continue
        existing.add(text.lower())
        new.append(ShoppingItem(shopping_list=shopping_list, text=text, aisle=classify(text), position=start + len(new)))
    ShoppingItem.objects.bulk_create(new)
    shopping_list.save(update_fields=["updated_at"])
    return len(new), len(texts) - len(new)


def _list_response(shopping_list, **extra):
    shopping_list.refresh_from_db()
    return JsonResponse({"ok": True, "list": shopping_list.to_dict(), **extra})


@login_required
@require_http_methods(["GET"])
def lists(request):
    qs = ShoppingList.objects.filter(user=request.user).prefetch_related("items")
    return JsonResponse({"lists": [sl.to_dict() for sl in qs], "aisles": aisle_options()})


@json_post
def create_list(request, data):
    name = _clean_name(data.get("name")) or "Shopping list"
    if ShoppingList.objects.filter(user=request.user).count() >= MAX_LISTS:
        return JsonResponse({"error": f"You can have up to {MAX_LISTS} lists."}, status=400)
    shopping_list = ShoppingList.objects.create(user=request.user, name=name)
    added, skipped = _add_items(shopping_list, _clean_items(data.get("items")))
    return _list_response(shopping_list, added=added, skipped=skipped)


@json_post
def update_list(request, data, list_id):
    """Rename a list and/or switch its aisle view."""
    shopping_list = _get_list(request, list_id)
    fields = []
    if "name" in data:
        name = _clean_name(data.get("name"))
        if not name:
            return JsonResponse({"error": "Name can't be empty."}, status=400)
        shopping_list.name = name
        fields.append("name")
    if "group_by_aisle" in data:
        shopping_list.group_by_aisle = bool(data["group_by_aisle"])
        fields.append("group_by_aisle")
    if "add_to_pantry" in data:
        shopping_list.add_to_pantry = bool(data["add_to_pantry"])
        fields.append("add_to_pantry")
    if fields:
        shopping_list.save(update_fields=[*fields, "updated_at"])
    return _list_response(shopping_list)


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
            return JsonResponse({"error": str(exc)}, status=502)
        for item, aisle in zip(pending, aisles):
            item.aisle = aisle
        ShoppingItem.objects.bulk_update(pending, ["aisle"])
    return _list_response(shopping_list, sorted=len(pending))


@json_post
def delete_list(request, data, list_id):
    _get_list(request, list_id).delete()
    return JsonResponse({"ok": True})


@json_post
def add_items(request, data, list_id):
    shopping_list = _get_list(request, list_id)
    texts = _clean_items(data.get("items"))
    if not texts:
        return JsonResponse({"error": "Nothing to add."}, status=400)
    added, skipped = _add_items(shopping_list, texts)
    return _list_response(shopping_list, added=added, skipped=skipped)


@json_post
def clear_checked(request, data, list_id):
    shopping_list = _get_list(request, list_id)
    shopping_list.items.filter(checked=True).delete()
    shopping_list.save(update_fields=["updated_at"])
    return _list_response(shopping_list)


@json_post
def update_item(request, data, item_id):
    item = _get_item(request, item_id)
    fields = []
    if "text" in data:
        text = " ".join(str(data["text"] or "").split())[:MAX_ITEM]
        if not text:
            return JsonResponse({"error": "Item can't be empty."}, status=400)
        item.text = text
        fields.append("text")
        if "aisle" not in data:
            item.aisle = classify(text)   # re-sort after an edit; "" lets the AI place it
            fields.append("aisle")
    if "aisle" in data:
        if data["aisle"] not in AISLES:
            return JsonResponse({"error": "Unknown aisle."}, status=400)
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
        PantryItem.objects.filter(user=request.user, from_shopping_item=item).delete()
        pantry = "removed"
    return _list_response(item.shopping_list, pantry=pantry)


@json_post
def delete_item(request, data, item_id):
    item = _get_item(request, item_id)
    shopping_list = item.shopping_list
    item.delete()
    shopping_list.save(update_fields=["updated_at"])
    return _list_response(shopping_list)


@json_post
@requires_feature("ai_planning")
def meal_plan_items(request, data):
    """Build a merged shopping list for a meal plan's dishes (items only; the client picks the list)."""
    days = clean_meal_plan(data.get("days"))
    if not days:
        return JsonResponse({"error": "This meal plan has no dishes."}, status=400)
    title = _clean_name(data.get("title")) or "Meal plan"
    servings = request.user.default_servings or 2
    language = request.session.get("language", "English")
    try:
        items = meal_plan_shopping_items(title, days, servings, language, user=request.user)
    except ShoppingListError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    if not items:
        return JsonResponse({"error": "Couldn't find any ingredients for this plan."}, status=502)
    return JsonResponse({"ok": True, "items": items, "servings": servings})


# ── Pantry ────────────────────────────────────────────────────

MAX_PANTRY = 500
PANTRY_SKIP_AISLES = {"household"}   # bin bags aren't something to cook with


def _add_to_pantry(user, texts, source=None) -> list[str]:
    """Add items by name (quantities stripped), skipping ones already there. Returns the names added."""
    existing = {n.lower() for n in PantryItem.objects.filter(user=user).values_list("name", flat=True)}
    room = MAX_PANTRY - len(existing)
    added = []
    for text in texts:
        name = pantry_name(text)
        aisle = classify(name) or (source.aisle if source else "")
        if not name or name.lower() in existing or aisle in PANTRY_SKIP_AISLES or len(added) >= room:
            continue
        existing.add(name.lower())
        PantryItem.objects.create(user=user, name=name, aisle=aisle, from_shopping_item=source)
        added.append(name)
    return added


def _pantry_response(user, **extra):
    items = [p.to_dict() for p in PantryItem.objects.filter(user=user)]
    return JsonResponse({"ok": True, "items": items, "aisles": aisle_options(), **extra})


@login_required
@require_http_methods(["GET"])
def pantry(request):
    return _pantry_response(request.user)


@json_post
def pantry_add(request, data):
    texts = _clean_items(data.get("items"))
    if not texts:
        return JsonResponse({"error": "Nothing to add."}, status=400)
    added = _add_to_pantry(request.user, texts)
    return _pantry_response(request.user, added=added)


@json_post
def pantry_delete(request, data, item_id):
    get_object_or_404(PantryItem, id=item_id, user=request.user).delete()
    return _pantry_response(request.user)


@json_post
def pantry_clear(request, data):
    PantryItem.objects.filter(user=request.user).delete()
    return _pantry_response(request.user)
