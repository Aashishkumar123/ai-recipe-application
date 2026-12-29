import json
import secrets
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from loguru import logger

from ai_recipe_app.models import Chat, ChatMessage
from billing.plans import can, requires_feature, upgrade_message
from .models import UserIntegrations
from ui.i18n import gettext as _t
from .services import (
    TodoistError, WebhookURLError, build_meal_plan_calendar, deliver_webhook,
    parse_bot_json, serialize_message, todoist_account_name, todoist_add_shopping_list,
    validate_webhook_url,
)

MAX_SHOPPING_ITEMS = 50


def _json_body(request):
    try:
        return json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return None


def calendar_urls(request, integration) -> dict:
    """Subscribe URLs for the user's meal-plan calendar feed (empty when disabled)."""
    if not integration.calendar_token:
        return {}
    https_url = request.build_absolute_uri(f"/integrations/calendar/{integration.calendar_token}.ics")
    webcal_url = "webcal://" + https_url.split("://", 1)[1]
    return {"https": https_url, "webcal": webcal_url}


# ── Settings endpoints (session auth) ─────────────────────────

@login_required
@csrf_protect
@require_http_methods(["POST"])
def calendar_settings(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    integration = UserIntegrations.for_user(request.user)
    action = data.get("action")
    if action in ("enable", "regenerate") and not can(request.user, "integrations"):
        return JsonResponse(upgrade_message("integrations"), status=402)
    if action in ("enable", "regenerate"):
        integration.rotate_calendar_token()
    elif action == "disable":
        integration.calendar_token = ""
        integration.save(update_fields=["calendar_token"])
    else:
        return JsonResponse({"error": _t("Unknown action")}, status=400)
    return JsonResponse({"ok": True, "urls": calendar_urls(request, integration)})


@login_required
@csrf_protect
@require_http_methods(["POST"])
@requires_feature("integrations")
def todoist_connect(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    token = str(data.get("token", "")).strip()
    if not token:
        return JsonResponse({"error": _t("Paste your Todoist API token.")}, status=400)
    try:
        account = todoist_account_name(token)
    except TodoistError as exc:
        return JsonResponse({"error": _t(str(exc))}, status=400)
    integration = UserIntegrations.for_user(request.user)
    integration.todoist_token = token
    integration.todoist_account = account[:255]
    integration.save(update_fields=["todoist_token", "todoist_account"])
    return JsonResponse({"ok": True, "account": integration.todoist_account})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def todoist_disconnect(request):
    integration = UserIntegrations.for_user(request.user)
    integration.todoist_token = ""
    integration.todoist_account = ""
    integration.save(update_fields=["todoist_token", "todoist_account"])
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
@requires_feature("integrations")
def todoist_send(request):
    """Add a recipe's ingredients to Todoist as a shopping list."""
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    integration = UserIntegrations.for_user(request.user)
    if not integration.todoist_token:
        return JsonResponse({"error": _t("Connect Todoist in Settings → Integrations first.")}, status=400)

    title = str(data.get("title", "")).strip()[:200] or "Recipe"
    items = [str(i).strip()[:500] for i in data.get("items", []) if str(i).strip()][:MAX_SHOPPING_ITEMS]
    if not items:
        return JsonResponse({"error": _t("No ingredients to send.")}, status=400)
    try:
        added = todoist_add_shopping_list(integration.todoist_token, title, items)
    except TodoistError as exc:
        return JsonResponse({"error": _t(str(exc))}, status=502)
    logger.info("todoist shopping list | user={} title={!r} items={}", request.user, title, added)
    return JsonResponse({"ok": True, "added": added})


@login_required
@csrf_protect
@require_http_methods(["POST"])
@requires_feature("integrations")
def webhook_save(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    url = str(data.get("url", "")).strip()
    try:
        validate_webhook_url(url)
    except WebhookURLError as exc:
        return JsonResponse({"error": _t(str(exc))}, status=400)
    integration = UserIntegrations.for_user(request.user)
    integration.webhook_url = url
    if not integration.webhook_secret:
        integration.webhook_secret = secrets.token_hex(24)
    integration.webhook_last_status = ""
    integration.webhook_last_delivery_at = None
    integration.save()
    return JsonResponse({"ok": True, "url": url, "secret": integration.webhook_secret})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def webhook_delete(request):
    integration = UserIntegrations.for_user(request.user)
    integration.webhook_url = ""
    integration.webhook_secret = ""
    integration.webhook_last_status = ""
    integration.webhook_last_delivery_at = None
    integration.save()
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
@requires_feature("integrations")
def webhook_test(request):
    integration = UserIntegrations.for_user(request.user)
    if not integration.webhook_url:
        return JsonResponse({"error": _t("Add a webhook URL first.")}, status=400)
    status = deliver_webhook(integration, "ping", {"message": _t("Test event from Recipe Chef")})
    return JsonResponse({"ok": status[:1] == "2", "status": status})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def api_token_settings(request):
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    integration = UserIntegrations.for_user(request.user)
    if data.get("action") == "generate" and not can(request.user, "integrations"):
        return JsonResponse(upgrade_message("integrations"), status=402)
    if data.get("action") == "generate":
        token = integration.rotate_api_token()
        return JsonResponse({"ok": True, "token": token, "prefix": integration.api_token_prefix})
    if data.get("action") == "revoke":
        integration.api_token_hash = ""
        integration.api_token_prefix = ""
        integration.api_token_created_at = None
        integration.save(update_fields=["api_token_hash", "api_token_prefix", "api_token_created_at"])
        return JsonResponse({"ok": True})
    return JsonResponse({"error": _t("Unknown action")}, status=400)


# ── Calendar feed (secret-URL auth) ───────────────────────────

@require_http_methods(["GET"])
def calendar_feed(request, token):
    integration = (UserIntegrations.objects.select_related("user")
                   .filter(calendar_token=token).exclude(calendar_token="").first())
    # The feed stops (looks like a dead link) when the owner's plan no longer includes integrations
    if not integration or not can(integration.user, "integrations"):
        return HttpResponse("Not found", status=404, content_type="text/plain")
    messages = (ChatMessage.objects
                .filter(chat__user_id=integration.user_id, chat__is_locked=False, sender="bot",
                        raw_content__contains='"meal_plan"')
                .order_by("-timestamp")[:100])
    base_url = request.build_absolute_uri("/").rstrip("/")
    response = HttpResponse(build_meal_plan_calendar(messages, base_url), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'inline; filename="recipe-chef-meal-plans.ics"'
    return response


# ── Read-only API (bearer-token auth) ─────────────────────────

def api_token_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        integration = None
        if token:
            integration = (UserIntegrations.objects.select_related("user")
                           .filter(api_token_hash=UserIntegrations.hash_token(token)).first())
        if not integration or not integration.user.is_active:
            return JsonResponse({"error": _t("Invalid or missing API token")}, status=401)
        if not can(integration.user, "integrations"):
            return JsonResponse(upgrade_message("integrations"), status=402)
        request.api_user = integration.user
        return view(request, *args, **kwargs)
    return wrapper


@require_http_methods(["GET"])
@api_token_required
def api_chats(request):
    chats = Chat.objects.filter(user=request.api_user).order_by("-created_at")
    return JsonResponse({"chats": [
        {
            "id":         str(chat.id),
            "title":      chat.title,
            "is_pinned":  chat.is_pinned,
            "is_public":  chat.is_public,
            "is_archived": chat.is_archived,
            "is_locked":  chat.is_locked,
            "created_at": chat.created_at.isoformat(),
        }
        for chat in chats
    ]})


@require_http_methods(["GET"])
@api_token_required
def api_chat_detail(request, chat_id):
    chat = Chat.objects.filter(user=request.api_user, id=chat_id).first()
    if not chat:
        return JsonResponse({"error": _t("Chat not found")}, status=404)
    if chat.is_locked:   # locked chats stay behind the passcode, which the API can't ask for
        return JsonResponse({"error": _t("This chat is locked. Remove the lock in the app to read it here.")}, status=423)
    messages = chat.messages.order_by("timestamp")
    return JsonResponse({
        "id":         str(chat.id),
        "title":      chat.title,
        "created_at": chat.created_at.isoformat(),
        "messages":   [serialize_message(m, request) for m in messages],
    })


@require_http_methods(["GET"])
@api_token_required
def api_recipes(request):
    """Every recipe, pantry recipe and meal plan the user has generated, as structured JSON."""
    messages = (ChatMessage.objects.filter(chat__user=request.api_user, sender="bot", chat__is_locked=False)
                .select_related("chat").order_by("-timestamp"))
    results = []
    for msg in messages:
        data = parse_bot_json(msg.raw_content)
        if data and data.get("mode") in ("recipe", "pantry", "meal_plan"):
            results.append({
                "chat_id":    str(msg.chat_id),
                "chat_title": msg.chat.title,
                "created_at": msg.timestamp.isoformat(),
                "content":    data,
            })
    return JsonResponse({"recipes": results})
