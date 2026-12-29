import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from ai_recipe_app.models import Chat
from authentication.diet import client_config
from integrations.models import UserIntegrations
from .models import Collection, CollectionRecipe, SavedRecipe, parse_minutes
from .sharing import describe, first_paragraph, new_share_token, preview_png
from ui.i18n import gettext as _t

MAX_HTML = 200_000
MAX_TAGS = 10
MAX_TAG_LEN = 24
MAX_COLLECTIONS = 50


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


def _text(value, limit) -> str:
    return " ".join(str(value or "").split())[:limit]


def clean_tags(values) -> list[str]:
    if not isinstance(values, list):
        return []
    tags, seen = [], set()
    for value in values:
        tag = _text(value, MAX_TAG_LEN).lstrip("#")
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
    return tags[:MAX_TAGS]


def all_tags(recipes) -> list[str]:
    seen = {}
    for recipe in recipes:
        for tag in recipe.tags:
            seen.setdefault(tag.lower(), tag)
    return sorted(seen.values(), key=str.lower)


# ── Pages ─────────────────────────────────────────────────────

@login_required
def cookbook(request):
    recipes = list(SavedRecipe.objects.filter(user=request.user))
    # Recipes saved before their photo was cached (or before images existed) pick it up now
    for recipe in recipes:
        if not recipe.image_url:
            recipe.attach_cached_image()
    collections = Collection.objects.filter(user=request.user)
    return render(request, "cookbook.html", {
        "recipes":  recipes,
        "collections_data": [c.to_dict(request) for c in collections],
        # (name, ISO code): the page shows each country's name in the interface language
        "cuisines": sorted({(r.cuisine, r.region) for r in recipes if r.cuisine}),
        "tags":     all_tags(recipes),
    })


@login_required
def recipe_detail(request, recipe_id):
    recipe = get_object_or_404(SavedRecipe, id=recipe_id, user=request.user)
    return render(request, "cookbook_recipe.html", {
        "recipe":    recipe,
        "all_tags":  all_tags(SavedRecipe.objects.filter(user=request.user)),
        "todoist_connected": UserIntegrations.objects.filter(user=request.user).exclude(todoist_token="").exists(),
        "diet_config": client_config(request.user),
        "share_url": request.build_absolute_uri(reverse("public_recipe", args=[recipe.share_token])) if recipe.share_token else "",
        "collections": [
            {"id": c.id, "name": c.name, "has": c.id in set(recipe.collections.values_list("id", flat=True))}
            for c in Collection.objects.filter(user=request.user)
        ],
    })


# ── API ───────────────────────────────────────────────────────

@json_post
def save_recipe(request, data):
    """Save a recipe card from a chat. Saving the same title from the same chat again returns the existing one."""
    title = _text(data.get("title"), 200)
    html = str(data.get("html") or "")
    if not title or not html.strip():
        return JsonResponse({"error": _t("Nothing to save.")}, status=400)
    if len(html) > MAX_HTML:
        return JsonResponse({"error": _t("This recipe is too large to save.")}, status=400)

    chat = None
    if data.get("chat_id"):
        chat = Chat.objects.filter(id=data["chat_id"], user=request.user).first()

    existing = SavedRecipe.objects.filter(user=request.user, source_chat=chat, title__iexact=title).first() if chat else None
    if existing:
        return JsonResponse({"ok": True, "recipe": existing.to_dict(), "created": False})

    prep, cook = _text(data.get("prep"), 40), _text(data.get("cook"), 40)
    times = [m for m in (parse_minutes(prep), parse_minutes(cook)) if m is not None]
    ingredients = data.get("ingredients") if isinstance(data.get("ingredients"), list) else []
    recipe = SavedRecipe.objects.create(
        user=request.user,
        source_chat=chat,
        title=title,
        html=html,
        kind="pantry" if data.get("kind") == "pantry" else "recipe",
        country=_text(data.get("country"), 80),
        difficulty=_text(data.get("difficulty"), 10).capitalize(),
        prep=prep,
        cook=cook,
        total_minutes=sum(times) if times else None,
        servings=_text(data.get("servings"), 20),
        ingredients="\n".join(_text(i, 120) for i in ingredients[:100] if str(i).strip()),
    )
    recipe.attach_cached_image()
    return JsonResponse({"ok": True, "recipe": recipe.to_dict(), "created": True})


@json_post
def delete_recipe(request, data, recipe_id):
    get_object_or_404(SavedRecipe, id=recipe_id, user=request.user).delete()
    return JsonResponse({"ok": True})


@json_post
def update_tags(request, data, recipe_id):
    recipe = get_object_or_404(SavedRecipe, id=recipe_id, user=request.user)
    recipe.tags = clean_tags(data.get("tags"))
    recipe.save(update_fields=["tags", "updated_at"])
    return JsonResponse({"ok": True, "recipe": recipe.to_dict()})


def _set_public(obj, public: bool) -> None:
    obj.is_public = bool(public)
    fields = ["is_public"]
    if obj.is_public and not obj.share_token:
        obj.share_token = new_share_token()
        fields.append("share_token")
    obj.save(update_fields=fields + ["updated_at"])


@json_post
def share_recipe(request, data, recipe_id):
    """Turn a recipe's public link on or off."""
    recipe = get_object_or_404(SavedRecipe, id=recipe_id, user=request.user)
    _set_public(recipe, data.get("public"))
    return JsonResponse({"ok": True, "is_public": recipe.is_public,
                         "url": request.build_absolute_uri(reverse("public_recipe", args=[recipe.share_token]))
                         if recipe.share_token else ""})


@json_post
def recipe_collections(request, data, recipe_id):
    """Set which collections a recipe is in (from the recipe page)."""
    recipe = get_object_or_404(SavedRecipe, id=recipe_id, user=request.user)
    wanted = set(Collection.objects.filter(user=request.user, id__in=_ids(data.get("collection_ids"))).values_list("id", flat=True))
    current = set(recipe.collections.values_list("id", flat=True))
    CollectionRecipe.objects.filter(recipe=recipe, collection_id__in=current - wanted).delete()
    CollectionRecipe.objects.bulk_create([CollectionRecipe(collection_id=c, recipe=recipe) for c in wanted - current])
    Collection.objects.filter(id__in=wanted ^ current).update(updated_at=timezone.now())
    return JsonResponse({"ok": True, "collection_ids": sorted(wanted)})


# ── Collections ───────────────────────────────────────────────

def _ids(values) -> list[int]:
    return [int(v) for v in values if str(v).isdigit()] if isinstance(values, list) else []


def _set_recipes(collection, recipe_ids) -> None:
    """Make the collection hold exactly these recipes (the user's own), keeping existing ones' order."""
    wanted = list(dict.fromkeys(SavedRecipe.objects.filter(user=collection.user, id__in=_ids(recipe_ids))
                                .values_list("id", flat=True)))
    CollectionRecipe.objects.filter(collection=collection).exclude(recipe_id__in=wanted).delete()
    have = set(CollectionRecipe.objects.filter(collection=collection).values_list("recipe_id", flat=True))
    CollectionRecipe.objects.bulk_create([CollectionRecipe(collection=collection, recipe_id=r) for r in wanted if r not in have])


@json_post
def create_collection(request, data):
    name = _text(data.get("name"), 60)
    if not name:
        return JsonResponse({"error": _t("Give the collection a name.")}, status=400)
    if Collection.objects.filter(user=request.user).count() >= MAX_COLLECTIONS:
        return JsonResponse({"error": _t("You can have up to {n} collections.", n=MAX_COLLECTIONS)}, status=400)
    collection = Collection.objects.create(user=request.user, name=name, description=_text(data.get("description"), 200))
    if "recipe_ids" in data:
        _set_recipes(collection, data["recipe_ids"])
    return JsonResponse({"ok": True, "collection": collection.to_dict(request)})


@json_post
def update_collection(request, data, collection_id):
    collection = get_object_or_404(Collection, id=collection_id, user=request.user)
    if "name" in data:
        name = _text(data["name"], 60)
        if not name:
            return JsonResponse({"error": _t("Give the collection a name.")}, status=400)
        collection.name = name
    if "description" in data:
        collection.description = _text(data["description"], 200)
    collection.save()
    if "recipe_ids" in data:
        _set_recipes(collection, data["recipe_ids"])
    return JsonResponse({"ok": True, "collection": collection.to_dict(request)})


@json_post
def delete_collection(request, data, collection_id):
    """Deletes the folder only; its recipes stay in the cookbook."""
    get_object_or_404(Collection, id=collection_id, user=request.user).delete()
    return JsonResponse({"ok": True})


@json_post
def share_collection(request, data, collection_id):
    collection = get_object_or_404(Collection, id=collection_id, user=request.user)
    _set_public(collection, data.get("public"))
    return JsonResponse({"ok": True, "collection": collection.to_dict(request)})


# ── Public pages (no sign-in) ─────────────────────────────────

def _public_recipe(token):
    recipe = SavedRecipe.objects.filter(share_token=token, is_public=True).first()
    if not recipe:
        raise Http404
    return recipe


def _public_collection(token):
    collection = Collection.objects.filter(share_token=token, is_public=True).first()
    if not collection:
        raise Http404
    return collection


def _png(data: bytes) -> HttpResponse:
    response = HttpResponse(data, content_type="image/png")
    response["Cache-Control"] = "public, max-age=86400"
    return response


def _recipe_preview(recipe) -> bytes:
    return preview_png("Recipe", recipe.title, describe(recipe), [recipe.image_url] if recipe.image_url else [], [recipe.title])


def _collection_subtitle(collection, recipes) -> str:
    count = f"{len(recipes)} recipe{'' if len(recipes) == 1 else 's'}"
    return f"{count} · {collection.description}" if collection.description else count


def _collection_preview(collection, recipes) -> bytes:
    return preview_png("Recipe collection", collection.name, _collection_subtitle(collection, recipes),
                       [r.image_url for r in recipes if r.image_url], [r.title for r in recipes])


def public_recipe(request, token):
    recipe = _public_recipe(token)
    return render(request, "public/recipe.html", {
        "recipe": recipe,
        "meta": {
            "title": recipe.title,
            "description": first_paragraph(recipe.html) or describe(recipe) or "A recipe from Recipe Chef",
            "image": request.build_absolute_uri(reverse("public_recipe_preview", args=[token]))
                     + f"?v={int(recipe.updated_at.timestamp())}",
            "url": request.build_absolute_uri(),
        },
    })


def public_recipe_preview(request, token):
    return _png(_recipe_preview(_public_recipe(token)))


def public_collection(request, token):
    collection = _public_collection(token)
    recipes = list(collection.ordered_recipes())
    names = ", ".join(r.title for r in recipes[:3]) + ("…" if len(recipes) > 3 else "")
    return render(request, "public/collection.html", {
        "collection": collection,
        "recipes": recipes,
        "token": token,
        "meta": {
            "title": collection.name,
            "description": collection.description or (f"{_collection_subtitle(collection, recipes)}: {names}" if recipes else "A recipe collection"),
            "image": request.build_absolute_uri(reverse("public_collection_preview", args=[token]))
                     + f"?v={int(collection.updated_at.timestamp())}-{len(recipes)}",
            "url": request.build_absolute_uri(),
        },
    })


def public_collection_preview(request, token):
    collection = _public_collection(token)
    return _png(_collection_preview(collection, list(collection.ordered_recipes())))


def public_collection_recipe(request, token, recipe_id):
    collection = _public_collection(token)
    recipe = collection.recipes.filter(id=recipe_id).first()
    if not recipe:
        raise Http404
    return render(request, "public/recipe.html", {
        "recipe": recipe,
        "collection": collection,
        "token": token,
        "meta": {
            "title": recipe.title,
            "description": first_paragraph(recipe.html) or describe(recipe) or f"From the collection {collection.name}",
            "image": request.build_absolute_uri(reverse("public_collection_recipe_preview", args=[token, recipe.id]))
                     + f"?v={int(recipe.updated_at.timestamp())}",
            "url": request.build_absolute_uri(),
        },
    })


def public_collection_recipe_preview(request, token, recipe_id):
    recipe = _public_collection(token).recipes.filter(id=recipe_id).first()
    if not recipe:
        raise Http404
    return _png(_recipe_preview(recipe))


# Cooking the same dish again within this window (e.g. finishing cook mode, then "Cooked it") counts once
COOK_DEDUPE_HOURS = 6


@json_post
def record_cooked(request, data):
    """POST {title, source}: count a cooked dish for the admin dashboard's "most-cooked dishes"."""
    from datetime import timedelta

    from .models import CookEvent, dish_key

    title = _text(data.get("title"), 200)
    key = dish_key(title)
    if not key:
        return JsonResponse({"error": _t("A dish name is required.")}, status=400)
    source = data.get("source") if data.get("source") in dict(CookEvent.SOURCE_CHOICES) else "button"
    since = timezone.now() - timedelta(hours=COOK_DEDUPE_HOURS)
    if CookEvent.objects.filter(user=request.user, dish_key=key, created_at__gte=since).exists():
        return JsonResponse({"recorded": False})
    CookEvent.objects.create(user=request.user, title=title, dish_key=key, source=source)
    return JsonResponse({"recorded": True})
