import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from ai_recipe_app.models import Chat
from authentication.diet import client_config
from integrations.models import UserIntegrations
from .models import SavedRecipe, parse_minutes

MAX_HTML = 200_000
MAX_TAGS = 10
MAX_TAG_LEN = 24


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
    return render(request, "cookbook.html", {
        "recipes":  recipes,
        "cuisines": sorted({r.cuisine for r in recipes if r.cuisine}),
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
    })


# ── API ───────────────────────────────────────────────────────

@json_post
def save_recipe(request, data):
    """Save a recipe card from a chat. Saving the same title from the same chat again returns the existing one."""
    title = _text(data.get("title"), 200)
    html = str(data.get("html") or "")
    if not title or not html.strip():
        return JsonResponse({"error": "Nothing to save."}, status=400)
    if len(html) > MAX_HTML:
        return JsonResponse({"error": "This recipe is too large to save."}, status=400)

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
