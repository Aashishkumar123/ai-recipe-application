import re
import json
import uuid
from io import BytesIO
from django.conf import settings
from django.http import JsonResponse, StreamingHttpResponse, HttpResponse
from django.db.models import Q
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from langchain_core.messages import HumanMessage, AIMessage
from loguru import logger
from .chat import stream_recipe, identify_dish_from_image
from .importer import RecipeImportError, build_import_prompt, find_url
from .importer import extract as extract_recipe
from . import chat_lock
from .models import ChatMessage, Chat
from .utils import html_to_text, purge_expired_chats
from .llm_models import DEFAULT_KEY, grouped_models, resolve
from authentication.diet import client_config
from billing.plans import effective_plan, limit_reached, record_recipe
from .prompt import INSTRUCTION_STEPS_PROMPT
from integrations.models import UserIntegrations
from integrations.tasks import deliver_recipe_webhook
from authentication.throttle import ip_count, ip_count_add

# Longest chat message accepted (the box stops at this too). Long enough for a pasted recipe
# link or a big pantry, short enough that one request can't cost much.
MAX_MESSAGE_CHARS = 2000
# Step tips: the step text and the recipe title the browser sends with it
MAX_STEP_CHARS = 1000
MAX_RECIPE_TITLE_CHARS = 200
# A saved bot reply (rendered HTML), and how much of each earlier reply goes back to the
# model as history
MAX_SAVED_REPLY_CHARS = 400_000
MAX_HISTORY_CHARS = 8000
# A chat page opens with its newest messages; older ones load as you scroll up (older_messages)
CHAT_PAGE_SIZE = 20

logger.debug("Importing ai_recipe_app.views")


def _purge_expired_chats_daily(request):
    """Apply the user's history retention setting at most once per day per session."""
    if not request.user.is_authenticated or not request.user.history_retention_days:
        return
    today = timezone.localdate().isoformat()
    if request.session.get("history_purged_on") == today:
        return
    deleted = purge_expired_chats(request.user)
    request.session["history_purged_on"] = today
    if deleted:
        logger.info("Expired chats purged | user={} deleted={}", request.user, len(deleted))


def chat(request, chat_id=None):
    logger.debug("chat view | user={} chat_id={}", request.user, chat_id)
    _purge_expired_chats_daily(request)
    chat_obj = None
    if chat_id:
        try:
            chat_obj = Chat.objects.get(id=chat_id, user=request.user)
        except Exception:
            logger.warning("Chat not found or forbidden | chat_id={} user={}", chat_id, request.user)
            return render(request, "404.html")
        if chat_lock.blocked(chat_obj, request):
            return render(request, "chat_locked.html", {"chat_obj": chat_obj})
        all_messages = ChatMessage.objects.filter(chat=chat_obj)
        chat_total = all_messages.count()
        chat_history = list(all_messages.order_by("-timestamp", "-id")[:CHAT_PAGE_SIZE])[::-1]
        # Every question in the chat, for the header's message list (older ones load on demand)
        chat_prompts = [{"id": m_id, "text": text[:80]} for m_id, text in
                        all_messages.filter(sender="user").order_by("timestamp", "id").values_list("id", "content")]
        logger.debug("Loaded chat history | chat_id={} messages={} shown={}", chat_id, chat_total, len(chat_history))
    else:
        chat_history, chat_total, chat_prompts = [], 0, []
    todoist_connected = (request.user.is_authenticated and UserIntegrations.objects
                         .filter(user=request.user).exclude(todoist_token="").exists())
    # Recipes from this chat already in the cookbook, so their Save buttons start as "Saved"
    saved_recipes = {}
    if chat_obj:
        saved_recipes = {title.lower(): rid for rid, title in
                         chat_obj.saved_recipes.values_list("id", "title")}
    plan = effective_plan(request.user)
    current_model = resolve(request.session.get("llm_model"), plan)
    return render(request, "chat.html", {
        "chat_history": chat_history, "chat_obj": chat_obj, "todoist_connected": todoist_connected,
        "chat_total": chat_total, "chat_has_older": chat_total > len(chat_history), "chat_prompts": chat_prompts,
        "saved_recipes": saved_recipes,
        "llm_models": grouped_models(plan),
        "llm_model": current_model,
        "diet_config": client_config(request.user),
        "anon_left": anon_messages_left(request),
        "kitchen": _welcome_kitchen(request.user) if not chat_obj else None,
        "welcome_name": (request.user.name or "").split(" ")[0] if request.user.is_authenticated else "",
        "welcome_ideas": WELCOME_IDEAS,
        "max_message_chars": MAX_MESSAGE_CHARS,
        "start_temporary": bool(request.user.is_authenticated and not chat_obj and request.GET.get("temporary") == "1"),
    })


# Dish ideas on the empty chat; chat.js shows the set for the time of day (the visitor's clock)
WELCOME_IDEAS = [
    ("breakfast", [("🍳", "Masala omelette"), ("🥣", "Overnight oats"), ("🍅", "Shakshuka"), ("🍚", "Poha"),
                   ("🥞", "Banana pancakes"), ("🥑", "Avocado toast")]),
    ("lunch",     [("🍛", "Dal tadka with rice"), ("🌯", "Paneer kathi roll"), ("🥗", "Greek salad"),
                   ("🍚", "Veggie fried rice"), ("🥪", "Chicken caesar wrap"), ("🍲", "Tomato soup and grilled cheese")]),
    ("dinner",    [("🍗", "Chicken tikka masala"), ("🍜", "Miso ramen"), ("🧈", "Butter paneer"),
                   ("🍋", "One-pan lemon chicken"), ("🥢", "Vegetable pad thai"), ("🍄", "Mushroom risotto")]),
    ("late",      [("🍜", "Masala maggi"), ("🧀", "Cheese toastie"), ("🍫", "Mug brownie"),
                   ("🍳", "Egg fried rice"), ("🌮", "Loaded nachos"), ("☕", "Hot chocolate")]),
]


def _welcome_kitchen(user) -> dict | None:
    """What the empty chat suggests from the user's own kitchen: things to use up, the pantry, a recipe to cook again."""
    if not user.is_authenticated:
        return None
    from datetime import timedelta

    from django.utils import timezone

    from cookbook.models import SavedRecipe
    from shopping.household import pantry_for

    pantry = pantry_for(user)
    soon = list(pantry.filter(expires_on__isnull=False, expires_on__lte=timezone.localdate() + timedelta(days=2))
                .order_by("expires_on").values_list("name", flat=True)[:6])
    again = SavedRecipe.objects.filter(user=user).order_by("-created_at").values("id", "title").first()
    kitchen = {"pantry_count": pantry.count(), "expiring": soon[:3], "expiring_count": len(soon), "cook_again": again}
    return kitchen if (kitchen["pantry_count"] or again) else None


def public_chat(request, chat_id):
    """Read-only public view — no authentication required."""
    try:
        chat_obj = Chat.objects.get(id=chat_id, is_public=True)
    except Chat.DoesNotExist:
        return render(request, "404.html", status=404)

    # Notify the owner when someone (not themselves) views their shared chat
    viewer = request.user
    if viewer.is_authenticated and viewer != chat_obj.user:
        from authentication.models import Notification
        already_notified = Notification.objects.filter(
            user=chat_obj.user, type="shared_chat_viewed", link=f"/chat/{chat_id}/"
        ).exists()
        if not already_notified:
            Notification.objects.create(
                user=chat_obj.user,
                type="shared_chat_viewed",
                title="Someone viewed your shared recipe",
                body=f'Your chat "{chat_obj.title}" was viewed by another user.',
                link=f"/chat/{chat_id}/",
            )

    chat_history = ChatMessage.objects.filter(chat=chat_obj).order_by("timestamp")
    return render(request, "shared_chat.html", {"chat_obj": chat_obj, "chat_history": chat_history})

# ── Signed-out visitors: a taste, then sign in ──

def anon_messages_left(request) -> int | None:
    """Free messages a signed-out visitor has left; None when signed in. Counted per browser
    session and per IP address per day, so clearing cookies doesn't start over."""
    if request.user.is_authenticated:
        return None
    by_session = settings.ANON_FREE_MESSAGES - request.session.get("anon_messages", 0)
    by_ip = settings.ANON_FREE_MESSAGES_PER_IP - ip_count(request, "anon-messages")
    return max(0, min(by_session, by_ip))


def anon_signin_required(request) -> JsonResponse | None:
    if anon_messages_left(request) == 0:
        return JsonResponse({
            "error": "Sign in to keep chatting — it's free, and your recipes, lists and pantry are saved.",
            "signin": True,
        }, status=401)
    return None


def record_anon_message(request) -> None:
    if not request.user.is_authenticated:
        request.session["anon_messages"] = request.session.get("anon_messages", 0) + 1
        ip_count_add(request, "anon-messages")


TEMP_HISTORY_TURNS = 10


def temporary_history(raw) -> list:
    """The earlier turns of a temporary chat, as sent by the page: [{"role": "user"|"bot", "content": "..."}].

    Same limits as stored history: the last TEMP_HISTORY_TURNS messages, each cut to MAX_HISTORY_CHARS.
    """
    if not isinstance(raw, list):
        return []
    history = []
    for item in raw[-TEMP_HISTORY_TURNS:]:
        if not isinstance(item, dict) or not isinstance(item.get("content"), str):
            continue
        text = item["content"][:MAX_HISTORY_CHARS]
        if not text.strip():
            continue
        history.append(HumanMessage(content=text) if item.get("role") == "user" else AIMessage(content=text))
    return history


@csrf_protect
@require_http_methods(["POST"])
def chat_message(request):
    """Stream the recipe response as Server-Sent Events."""
    try:
        data = json.loads(request.body)
        dish_name = data.get("message", "").strip()
        chat_id   = data.get("chat_id")
        # Temporary chat: nothing is stored; the page sends the earlier turns itself
        temporary = bool(data.get("temporary")) and request.user.is_authenticated
        if temporary:
            chat_id = None
    except (json.JSONDecodeError, AttributeError):
        logger.warning("chat_message | invalid JSON from user={}", request.user)
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not dish_name:
        logger.warning("chat_message | empty message from user={}", request.user)
        return JsonResponse({"error": "Message cannot be empty"}, status=400)
    if len(dish_name) > MAX_MESSAGE_CHARS:
        return JsonResponse({"error": f"Messages can be up to {MAX_MESSAGE_CHARS:,} characters."}, status=400)

    signin = anon_signin_required(request)
    if signin:
        return signin
    if chat_id and request.user.is_authenticated:
        target = Chat.objects.filter(id=chat_id, user=request.user).first()
        if chat_lock.blocked(target, request):
            return chat_lock.locked_response()
    limit = limit_reached(request)
    if limit:
        return JsonResponse(limit, status=429)

    # A link in the message imports the recipe from that page (a failed import isn't counted)
    prompt_text, chat_title = dish_name, dish_name
    link = find_url(dish_name)
    if link:
        try:
            source = extract_recipe(link[0])
        except RecipeImportError as exc:
            logger.info("recipe import failed | url={} reason={}", link[0], exc)
            return JsonResponse({"error": str(exc)}, status=422)
        prompt_text = build_import_prompt(source, link[1])
        chat_title = f"🔗 {source['title'] or source['site']}"
    record_recipe(request)
    record_anon_message(request)
    anon_left = anon_messages_left(request)

    language = request.session.get("language", "English")
    # The picker sends its choice with each message; fall back to the one saved in the session.
    # Models above the user's plan fall back to the default.
    model_option = resolve(data.get("model") or request.session.get("llm_model"), effective_plan(request.user))
    request.session["llm_model"] = model_option.key
    if temporary:   # don't write what was asked to the logs either
        logger.info("chat_message | user={} temporary language={} model={}", request.user, language, model_option.key)
    else:
        logger.info(
            "chat_message | user={} dish={!r} chat_id={} language={} model={}",
            request.user, dish_name, chat_id, language, model_option.key,
        )

    # Resolve or create the Chat row (authenticated users only)
    chat_obj = None
    lc_history = []
    if temporary:
        lc_history = temporary_history(data.get("history"))
    elif request.user.is_authenticated:
        if chat_id:
            chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
            if chat_obj:
                logger.debug("Resumed existing chat | chat_id={}", chat_id)
                if chat_obj.is_archived:   # a new message brings an archived chat back to the sidebar
                    chat_obj.is_archived = False
                    chat_obj.save(update_fields=["is_archived"])
            else:
                logger.warning("chat_id {} not found for user={} — creating new", chat_id, request.user)

        if chat_obj is None:
            chat_obj = Chat.objects.create(title=chat_title[:255], user=request.user)
            logger.info("New Chat created | id={} title={!r} user={}", chat_obj.id, chat_obj.title, request.user)
        else:
            # The newest 10 messages, oldest first (not the first 10 of a long chat)
            past = list(ChatMessage.objects.filter(chat=chat_obj).order_by("-timestamp", "-id")[:10])[::-1]
            for msg in past:
                if msg.sender == "user":
                    lc_history.append(HumanMessage(content=msg.content[:MAX_HISTORY_CHARS]))
                else:
                    text = msg.raw_content or html_to_text(msg.content)
                    lc_history.append(AIMessage(content=text[:MAX_HISTORY_CHARS]))
            logger.debug("History loaded | chat_id={} turns={}", chat_obj.id, len(lc_history))

        ChatMessage.objects.create(chat=chat_obj, sender="user", content=dish_name)
        logger.debug("User message saved | chat_id={}", chat_obj.id)

    def event_stream():
        try:
            # Emit chat_id first so the client can save partial content on abort
            if chat_obj:
                yield f"data: {json.dumps({'chat_id': str(chat_obj.id), 'chat_title': chat_obj.title})}\n\n"

            for token in stream_recipe(prompt_text, language, lc_history, user=request.user,
                                       model_key=model_option.key):
                yield f"data: {json.dumps({'token': token})}\n\n"

            done_payload = {"done": True, "model": model_option.label}
            if anon_left is not None:
                done_payload["anon_left"] = anon_left
            if chat_obj:
                done_payload["chat_id"] = str(chat_obj.id)
                done_payload["chat_title"] = chat_obj.title
            yield f"data: {json.dumps(done_payload)}\n\n"
        except Exception as e:
            logger.error("event_stream error | dish={!r} model={} error={}",
                         "(temporary)" if temporary else dish_name, model_option.key, e)
            message = str(e) if model_option.key == DEFAULT_KEY else f"{model_option.label} couldn't answer: {e}"
            yield f"data: {json.dumps({'error': message[:300]})}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@csrf_protect
@require_http_methods(["POST"])
def image_recipe(request):
    """Two-step flow: identify dish from uploaded image, then stream the recipe."""
    if not settings.IMAGE_TO_RECIPE_ENABLED:
        return JsonResponse({"error": "Image to Recipe is coming soon.", "coming_soon": True}, status=403)
    image_file = request.FILES.get("image")
    if not image_file:
        return JsonResponse({"error": "No image uploaded"}, status=400)
    signin = anon_signin_required(request)
    if signin:
        return signin
    if request.user.is_authenticated and request.POST.get("chat_id", "").strip():
        target = Chat.objects.filter(id=request.POST["chat_id"].strip(), user=request.user).first()
        if chat_lock.blocked(target, request):
            return chat_lock.locked_response()
    limit = limit_reached(request)
    if limit:
        return JsonResponse(limit, status=429)
    record_recipe(request)
    record_anon_message(request)
    anon_left = anon_messages_left(request)

    language    = request.session.get("language", "English")
    image_bytes = image_file.read()
    image_file.seek(0)  # rewind so we can save to storage after reading

    result    = identify_dish_from_image(image_bytes, language)
    dish_name = result.get("dish")
    logger.info("image_recipe | dish={!r} user={}", dish_name, request.user)

    chat_obj = None
    if request.user.is_authenticated and not request.POST.get("temporary"):
        chat_id = request.POST.get("chat_id", "").strip()
        if chat_id:
            chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
        if chat_obj is None:
            title    = dish_name[:255] if dish_name else "Image Recipe"
            chat_obj = Chat.objects.create(title=title, user=request.user)
            logger.info("image_recipe | new chat created | chat_id={}", chat_obj.id)
        user_msg = ChatMessage(chat=chat_obj, sender="user", content="Recipe from image")
        user_msg.image.save(image_file.name or "upload.jpg", image_file, save=True)
        logger.info("image_recipe | image saved to chat message | chat_id={}", chat_obj.id)

    def event_stream():
        try:
            if chat_obj:
                yield f"data: {json.dumps({'chat_id': str(chat_obj.id), 'chat_title': chat_obj.title})}\n\n"

            if not dish_name:
                error_msg = result.get("error", "Could not identify the specific dish.")
                yield f"data: {json.dumps({'token': json.dumps({'mode': 'off_topic', 'message': error_msg})})}\n\n"
            else:
                for token in stream_recipe(dish_name, language, user=request.user,
                                           model_key=resolve(request.session.get("llm_model"),
                                                             effective_plan(request.user)).key):
                    yield f"data: {json.dumps({'token': token})}\n\n"

            done_payload = {"done": True}
            if anon_left is not None:
                done_payload["anon_left"] = anon_left
            if chat_obj:
                done_payload["chat_id"]    = str(chat_obj.id)
                done_payload["chat_title"] = chat_obj.title
            yield f"data: {json.dumps(done_payload)}\n\n"
        except Exception as e:
            logger.error("image_recipe stream error | {}", e)
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


@require_http_methods(["GET", "POST"])
def todays_meals(request):
    """Today's menu on the empty chat. GET: the day's menu (made on first ask); POST: "New ideas".
    ?day=YYYY-MM-DD is the visitor's date, so it changes at their midnight."""
    from . import daily_meals

    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in to see today's menu."}, status=401)
    day = daily_meals.today_for(request.GET.get("day"))
    language = request.session.get("language", "English")
    try:
        if request.method == "POST":
            row = daily_meals.shuffle(request.user, day, language)
            if row is None:
                return JsonResponse({"error": "That's all the new ideas for today. Come back tomorrow."}, status=429)
        else:
            row = daily_meals.todays_menu(request.user, day, language)
    except daily_meals.MealsUnavailable:
        return JsonResponse({"error": "Couldn't make today's menu. Try again in a moment."}, status=503)
    return JsonResponse({"day": row.day.isoformat(), "meals": row.meals,
                         "shuffles_left": max(0, daily_meals.MAX_SHUFFLES - row.shuffles)})


@require_http_methods(["GET"])
def older_messages(request):
    """The CHAT_PAGE_SIZE messages before message `before` in a chat, as rendered HTML for the chat page."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    chat_obj = Chat.objects.filter(id=_uuid_or_none(request.GET.get("chat_id")), user=request.user).first()
    if not chat_obj:
        return JsonResponse({"error": "Chat not found"}, status=404)
    if chat_lock.blocked(chat_obj, request):
        return chat_lock.locked_response()
    try:
        cursor = ChatMessage.objects.get(chat=chat_obj, id=int(request.GET.get("before", "")))
    except (ValueError, ChatMessage.DoesNotExist):
        return JsonResponse({"error": "Unknown message"}, status=400)
    older = ChatMessage.objects.filter(chat=chat_obj).filter(
        Q(timestamp__lt=cursor.timestamp) | Q(timestamp=cursor.timestamp, id__lt=cursor.id))
    page = list(older.order_by("-timestamp", "-id")[:CHAT_PAGE_SIZE + 1])
    has_more = len(page) > CHAT_PAGE_SIZE
    messages = page[:CHAT_PAGE_SIZE][::-1]
    html = render_to_string("partials/chat_messages.html", {"messages": messages, "chat_obj": chat_obj})
    return JsonResponse({"html": html, "has_more": has_more, "count": len(messages)})


@require_http_methods(["GET"])
def sidebar_chats(request):
    """More sidebar rows: the next page after chat `before`, or (with `q`) chats whose title matches.
    Pinned chats are always on the page already, so they're left out."""
    from context_processors import SIDEBAR_PAGE_SIZE, bucket_starts, chat_bucket
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    chats = Chat.objects.filter(user=request.user, is_archived=False, is_pinned=False)
    q = request.GET.get("q", "").strip()[:100]
    if q:
        chats = chats.filter(title__icontains=q)
    elif request.GET.get("before"):
        cursor = chats.filter(id=_uuid_or_none(request.GET["before"])).first()
        if not cursor:
            return JsonResponse({"error": "Unknown chat"}, status=400)
        chats = chats.filter(Q(created_at__lt=cursor.created_at) | Q(created_at=cursor.created_at, id__lt=cursor.id))
    page = list(chats.order_by("-created_at", "-id")[:SIDEBAR_PAGE_SIZE + 1])
    has_more = len(page) > SIDEBAR_PAGE_SIZE
    page = page[:SIDEBAR_PAGE_SIZE]
    starts = bucket_starts()
    items = []
    for chat in page:
        bucket = chat_bucket(chat, starts)
        items.append({"id": str(chat.id), "bucket": bucket,
                      "html": render_to_string("partials/sidebar_chat_item.html", {"chat": chat, "bucket": bucket})})
    return JsonResponse({"items": items, "has_more": has_more, "before": items[-1]["id"] if items else None})


def _uuid_or_none(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


@csrf_protect
@require_http_methods(["POST"])
def rename_chat(request):
    try:
        data = json.loads(request.body)
        chat_id = data.get("chat_id", "").strip()
        title   = data.get("title", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    if not chat_id or not title:
        return JsonResponse({"error": "chat_id and title are required"}, status=400)

    chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
    if not chat_obj:
        return JsonResponse({"error": "Chat not found"}, status=404)
    if chat_lock.blocked(chat_obj, request):
        return chat_lock.locked_response()

    chat_obj.title = title[:255]
    chat_obj.save(update_fields=["title"])
    logger.info("Chat renamed | chat_id={} user={} title={!r}", chat_id, request.user, title)
    return JsonResponse({"ok": True})


@csrf_protect
@require_http_methods(["POST"])
def delete_chat(request):
    try:
        data    = json.loads(request.body)
        chat_id = data.get("chat_id", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    if not chat_id:
        return JsonResponse({"error": "chat_id is required"}, status=400)

    chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
    if not chat_obj:
        return JsonResponse({"error": "Chat not found"}, status=404)
    if chat_lock.blocked(chat_obj, request):
        return chat_lock.locked_response()

    chat_obj.delete()
    logger.info("Chat deleted | chat_id={} user={}", chat_id, request.user)
    return JsonResponse({"ok": True})


@csrf_protect
@require_http_methods(["POST"])
def pin_chat(request):
    try:
        data    = json.loads(request.body)
        chat_id = data.get("chat_id", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    if not chat_id:
        return JsonResponse({"error": "chat_id is required"}, status=400)

    chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
    if not chat_obj:
        return JsonResponse({"error": "Chat not found"}, status=404)

    if not chat_obj.is_pinned:
        pinned_count = Chat.objects.filter(user=request.user, is_pinned=True).count()
        if pinned_count >= 5:
            return JsonResponse({"error": "limit", "message": "You can only pin up to 5 chats"}, status=400)

    chat_obj.is_pinned = not chat_obj.is_pinned
    chat_obj.save(update_fields=["is_pinned"])
    logger.info("Chat pin toggled | chat_id={} user={} pinned={}", chat_id, request.user, chat_obj.is_pinned)
    return JsonResponse({"ok": True, "pinned": chat_obj.is_pinned})


@csrf_protect
@require_http_methods(["POST"])
def save_bot_message(request):
    """Save the rendered HTML of a bot reply after streaming completes."""
    try:
        data = json.loads(request.body)
        chat_id  = data.get("chat_id", "").strip()
        html     = data.get("content", "").strip()
        markdown = data.get("markdown", "").strip()
    except json.JSONDecodeError:
        logger.warning("save_bot_message | invalid JSON from user={}", request.user)
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not chat_id or not html:
        logger.warning("save_bot_message | missing fields user={}", request.user)
        return JsonResponse({"error": "chat_id and content are required"}, status=400)
    if len(html) > MAX_SAVED_REPLY_CHARS or len(markdown) > MAX_SAVED_REPLY_CHARS:
        logger.warning("save_bot_message | reply too large ({} chars) user={}", len(html), request.user)
        return JsonResponse({"error": "Reply too large to save"}, status=413)

    if not request.user.is_authenticated:
        logger.warning("save_bot_message | unauthenticated request for chat_id={}", chat_id)
        return JsonResponse({"error": "Authentication required"}, status=401)

    chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
    if not chat_obj:
        logger.warning("save_bot_message | chat not found chat_id={} user={}", chat_id, request.user)
        return JsonResponse({"error": "Chat not found"}, status=404)
    if chat_lock.blocked(chat_obj, request):
        return chat_lock.locked_response()

    msg = ChatMessage.objects.create(chat=chat_obj, sender="bot", content=html, raw_content=markdown)
    logger.success("Bot message saved | chat_id={} user={}", chat_id, request.user)
    if UserIntegrations.objects.filter(user=request.user).exclude(webhook_url="").exists():
        try:
            deliver_recipe_webhook.enqueue(message_id=msg.pk)
        except Exception:
            logger.exception("webhook enqueue failed | chat_id={}", chat_id)
    return JsonResponse({"ok": True})


@csrf_protect
@require_http_methods(["POST"])
def download_pdf(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)

    try:
        data         = json.loads(request.body)
        html_content = data.get("html", "").strip()
        title        = data.get("title", "Recipe").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not html_content:
        return JsonResponse({"error": "No content"}, status=400)

    from fpdf import FPDF

    # Helvetica only covers Latin-1 (U+0000–U+00FF) — strip everything outside that range
    clean = re.sub(r"[^\x00-\xFF]", "", html_content)
    # Remove toolbar divs injected by chat UI
    clean = re.sub(r'<div[^>]*class="[^"]*mt-1[^"]*"[^>]*>.*?</div>', "", clean, flags=re.DOTALL)
    # Strip links/formatting tags, keep their text
    for tag in ("a", "strong", "b", "em", "i", "code", "span"):
        clean = re.sub(rf'<{tag}[^>]*>(.*?)</{tag}>', r'\1', clean, flags=re.DOTALL)

    def _text(s):
        """Strip remaining HTML tags and normalise whitespace."""
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', s)).strip()

    # Parse HTML into a flat list of (type, content) pairs
    elements = []
    for m in re.finditer(
        r'<(h1|h2|h3|p|ul|ol|blockquote)(?:\s[^>]*)?>(.+?)</\1>',
        clean, re.DOTALL | re.IGNORECASE,
    ):
        tag, body = m.group(1).lower(), m.group(2)
        if tag in ("h1", "h2", "h3"):
            t = _text(body)
            if t:
                elements.append((tag, t))
        elif tag == "p":
            t = _text(body)
            if t:
                elements.append(("p", t))
        elif tag == "ul":
            for li in re.findall(r'<li[^>]*>(.*?)</li>', body, re.DOTALL):
                t = _text(li)
                if t:
                    elements.append(("li", t))
        elif tag == "ol":
            for idx, li in enumerate(re.findall(r'<li[^>]*>(.*?)</li>', body, re.DOTALL), 1):
                t = _text(li)
                if t:
                    elements.append(("oli", (idx, t)))
        elif tag == "blockquote":
            t = _text(body)
            if t:
                elements.append(("blockquote", t))

    try:
        pdf = FPDF()
        pdf.set_margins(20, 22, 20)
        pdf.set_auto_page_break(auto=True, margin=22)
        pdf.add_page()
        W = pdf.w - pdf.l_margin - pdf.r_margin

        # ── Brand header ──────────────────────────────────────────────
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(249, 115, 22)
        pdf.cell(0, 6, "Recipe Chef", new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(253, 186, 116)
        pdf.set_line_width(0.5)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(7)

        # ── Content ───────────────────────────────────────────────────
        for etype, content in elements:

            if etype == "h1":
                pdf.set_font("Helvetica", "B", 22)
                pdf.set_text_color(194, 65, 12)
                pdf.multi_cell(W, 12, content, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)

            elif etype == "h2":
                pdf.ln(5)
                pdf.set_font("Helvetica", "B", 12)
                pdf.set_text_color(17, 24, 39)
                pdf.multi_cell(W, 7, content, new_x="LMARGIN", new_y="NEXT")
                pdf.set_draw_color(229, 231, 235)
                pdf.set_line_width(0.3)
                pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
                pdf.ln(3)

            elif etype == "h3":
                pdf.ln(3)
                pdf.set_font("Helvetica", "B", 10)
                pdf.set_text_color(107, 114, 128)
                pdf.multi_cell(W, 6, content, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(1)

            elif etype == "p":
                pdf.set_font("Helvetica", "", 10)
                pdf.set_text_color(107, 114, 128)
                pdf.multi_cell(W, 6, content, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(2)

            elif etype == "li":
                pdf.set_x(pdf.l_margin)
                pdf.set_font("Helvetica", "B", 14)
                pdf.set_text_color(249, 115, 22)
                pdf.cell(6, 6, "\xb7")          # middle dot bullet
                pdf.set_font("Helvetica", "", 10)
                pdf.set_text_color(55, 65, 81)
                pdf.multi_cell(W - 6, 6, content, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(0.5)

            elif etype == "oli":
                num, text = content
                pdf.set_x(pdf.l_margin)
                pdf.set_font("Helvetica", "B", 10)
                pdf.set_text_color(249, 115, 22)
                num_w = 9
                pdf.cell(num_w, 6.5, f"{num}.")
                pdf.set_font("Helvetica", "", 10)
                pdf.set_text_color(55, 65, 81)
                pdf.multi_cell(W - num_w, 6.5, text, new_x="LMARGIN", new_y="NEXT")
                pdf.ln(1.5)

            elif etype == "blockquote":
                pdf.ln(3)
                y0 = pdf.get_y()
                pdf.set_x(pdf.l_margin + 8)
                pdf.set_font("Helvetica", "I", 10)
                pdf.set_text_color(146, 64, 14)
                pdf.multi_cell(W - 8, 6, content, new_x="LMARGIN", new_y="NEXT")
                y1 = pdf.get_y()
                pdf.set_draw_color(249, 115, 22)
                pdf.set_line_width(2)
                pdf.line(pdf.l_margin + 2, y0, pdf.l_margin + 2, y1)
                pdf.ln(3)

        # ── Footer ────────────────────────────────────────────────────
        pdf.set_y(-14)
        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(156, 163, 175)
        pdf.cell(0, 6, "Generated by Recipe Chef", align="C")

        buffer = BytesIO()
        pdf.output(buffer)
    except Exception:
        logger.exception("download_pdf | fpdf2 error user={}", request.user)
        return JsonResponse({"error": "PDF generation failed"}, status=500)

    safe_name = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "recipe"
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{safe_name}.pdf"'
    logger.info("PDF downloaded | user={} title={!r}", request.user, title)
    return response


@csrf_protect
@require_http_methods(["POST"])
def share_chat(request):
    """Set a chat public or private and return its public URL."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)

    try:
        data = json.loads(request.body)
        chat_id   = data.get("chat_id", "").strip()
        make_public = data.get("public")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    if not chat_id or make_public is None:
        return JsonResponse({"error": "chat_id and public are required"}, status=400)

    chat_obj = Chat.objects.filter(id=chat_id, user=request.user).first()
    if not chat_obj:
        return JsonResponse({"error": "Chat not found"}, status=404)
    if chat_obj.is_locked and make_public:
        return JsonResponse({"error": "Locked chats can't be shared. Remove the lock first.", "locked": True},
                            status=423)

    chat_obj.is_public = bool(make_public)
    chat_obj.save(update_fields=["is_public"])
    logger.info("Chat share toggled | chat_id={} public={} user={}", chat_id, chat_obj.is_public, request.user)

    public_url = request.build_absolute_uri(f"/chat/public/{chat_obj.id}/") if chat_obj.is_public else None
    return JsonResponse({"ok": True, "is_public": chat_obj.is_public, "public_url": public_url})


@require_http_methods(["GET", "POST"])
@require_http_methods(["POST"])
@csrf_protect
def step_detail(request):
    """Return a cached or freshly generated explanation for a recipe instruction step."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    recipe = data.get("recipe", "").strip()
    step   = data.get("step", "").strip()
    if not step:
        return JsonResponse({"error": "Missing step"}, status=400)
    if len(step) > MAX_STEP_CHARS or len(recipe) > MAX_RECIPE_TITLE_CHARS:
        return JsonResponse({"error": "Step too long"}, status=400)

    from .models import StepDetail

    language  = request.session.get("language", "English")
    cache_key = StepDetail.make_key(recipe, step, language)
    cached = StepDetail.objects.filter(key=cache_key).first()
    if cached:
        logger.debug("step_detail cache hit | key={}", cache_key[:8])
        return JsonResponse({"detail": cached.detail, "cached": True})

    # Saved tips are free to show; a new one costs an AI call, so signed-out visitors get
    # ANON_STEP_TIPS_PER_IP a day
    if not request.user.is_authenticated:
        if ip_count(request, "anon-step-tips") >= settings.ANON_STEP_TIPS_PER_IP:
            return JsonResponse({"error": "Sign in to see more step tips — it's free.", "signin": True}, status=401)
        ip_count_add(request, "anon-step-tips")

    from langchain_core.messages import HumanMessage
    from .chat import llm, _parser

    context = f'for the recipe "{recipe}"' if recipe else ""
    try:
        result = (llm | _parser).invoke(
            [HumanMessage(
                content=INSTRUCTION_STEPS_PROMPT.substitute(
                    context=context, step=step, language=language))])
        StepDetail.objects.create(key=cache_key, step_text=step, detail=result)
        logger.info("step_detail cached | key={} recipe={!r} language={}", cache_key[:8], recipe, language)
        return JsonResponse({"detail": result, "cached": False})
    except Exception:
        logger.exception("step_detail failed | recipe={!r} step={!r}", recipe, step)
        return JsonResponse({"error": "Failed to get step detail"}, status=500)


@require_http_methods(["GET"])
def food_images(request):
    """Return Unsplash food images, served from DB cache after the first fetch."""
    import httpx
    from .models import FoodImageCache

    q = request.GET.get("q", "").strip()
    if not q:
        return JsonResponse({"images": []})

    cache_key = FoodImageCache.make_key(q)
    cached = FoodImageCache.lookup(q)
    if cached:
        logger.debug("food_images cache hit | q={!r}", q)
        return JsonResponse({"images": json.loads(cached.images_json)})

    access_key = getattr(settings, "UNSPLASH_ACCESS_KEY", "")
    if not access_key:
        return JsonResponse({"images": []})

    try:
        resp = httpx.get(
            "https://api.unsplash.com/search/photos",
            params={"query": q, "per_page": 3, "orientation": "landscape", "content_filter": "high"},
            headers={"Authorization": f"Client-ID {access_key}"},
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        logger.exception("food_images | Unsplash request failed q={!r}", q)
        return JsonResponse({"images": []})

    images = [
        {
            "url": photo["urls"]["small"],
            "alt": photo.get("alt_description") or q,
            "credit": {
                "name": photo["user"]["name"],
                "link": photo["user"]["links"]["html"]
                    + "?utm_source=recipe_chef&utm_medium=referral",
            },
        }
        for photo in data.get("results", [])
        if photo.get("urls", {}).get("small")
    ]

    FoodImageCache.objects.create(
        key=cache_key,
        query=q[:255],
        images_json=json.dumps(images),
    )
    logger.info("food_images | q={!r} fetched={} cached", q, len(images))
    return JsonResponse({"images": images})


@require_http_methods(["GET"])
def youtube_videos(request):
    """Return up to 3 YouTube video objects using scrapetube (no API key needed)."""
    import scrapetube
    q = request.GET.get("q", "").strip()
    if not q:
        return JsonResponse({"videos": []})

    try:
        raw = list(scrapetube.get_search(f"{q} recipe", limit=3))
        videos = []
        for v in raw:
            vid_id = v.get("videoId")
            if not vid_id:
                continue
            title   = v.get("title", {}).get("runs", [{}])[0].get("text", "")
            channel = (v.get("longBylineText") or v.get("shortBylineText") or {}).get("runs", [{}])[0].get("text", "")
            videos.append({
                "id":        vid_id,
                "title":     title,
                "thumbnail": f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg",
                "channel":   channel,
            })
        logger.info("youtube_videos | q={!r} results={}", q, len(videos))
        return JsonResponse({"videos": videos})
    except Exception:
        logger.exception("youtube_videos failed | q={!r}", q)
        return JsonResponse({"videos": []})


@csrf_protect
@require_http_methods(["POST"])
def set_model(request):
    """Remember the chat model picked in the chat input (per session, like the language)."""
    try:
        key = json.loads(request.body).get("model", "")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    option = resolve(key)
    if option.key != key:
        return JsonResponse({"error": "That model isn't available."}, status=400)
    if resolve(key, effective_plan(request.user)).key != key:
        from billing.plans import PLANS
        return JsonResponse({"error": f"{option.label} is part of {PLANS[option.tier]['name']}.",
                             "upgrade_url": "/billing/"}, status=402)
    request.session["llm_model"] = option.key
    return JsonResponse({"ok": True, "model": option.to_dict()})
