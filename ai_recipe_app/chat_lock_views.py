"""JSON endpoints for archiving and locking chats (the sidebar ⋯ menu, the lock modal, Settings → Privacy).

The rules live in chat_lock.py; these views only check input and ownership.
"""

import json
from functools import wraps

from django.utils import translation
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from loguru import logger

from authentication.utils import email_users

from . import chat_lock
from .models import Chat
from ui.i18n import gettext as _t


def _json_post(view):
    @csrf_protect
    @require_http_methods(["POST"])
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": _t("Authentication required")}, status=401)
        try:
            data = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": _t("Invalid JSON")}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({"error": _t("Invalid JSON")}, status=400)
        return view(request, data, *args, **kwargs)
    return wrapper


def _own_chat(request, data):
    chat_id = str(data.get("chat_id") or "").strip()
    if not chat_id:
        return None
    try:
        return Chat.objects.filter(id=chat_id, user=request.user).first()
    except Exception:   # not a UUID
        return None


def _wrong_passcode(request):
    if chat_lock.too_many_fails(request.user):
        return JsonResponse({"error": _t("Too many wrong passcodes. Try again in 15 minutes, or reset it from your email."),
                             "too_many": True}, status=429)
    return JsonResponse({"error": _t("Wrong passcode.")}, status=400)


@_json_post
def archive_chat(request, data):
    chat = _own_chat(request, data)
    if not chat:
        return JsonResponse({"error": _t("Chat not found")}, status=404)
    chat.is_archived = bool(data.get("archived", True))
    if chat.is_archived:
        chat.is_pinned = False   # an archived chat isn't in the sidebar, so it can't sit in Pinned
    chat.save(update_fields=["is_archived", "is_pinned"])
    logger.info("Chat archive toggled | chat_id={} archived={} user={}", chat.id, chat.is_archived, request.user)
    return JsonResponse({"ok": True, "archived": chat.is_archived})


@_json_post
def lock_chat(request, data):
    """Lock ({locked: true}) or remove the lock ({locked: false}) on one chat.

    The first lock also sets the passcode ({passcode: "1234"}). Removing a lock needs the
    session to be unlocked or the passcode in the request.
    """
    chat = _own_chat(request, data)
    if not chat:
        return JsonResponse({"error": _t("Chat not found")}, status=404)
    user = request.user

    if data.get("locked", True):
        if not chat_lock.has_passcode(user):
            code = data.get("passcode")
            if not chat_lock.valid_passcode(code):
                return JsonResponse({"error": _t("Choose a 4-digit passcode."), "needs_passcode": True}, status=400)
            chat_lock.set_passcode(user, code)
        chat.is_locked = True
        chat.is_public = False   # a locked chat can't have a public link
        chat.save(update_fields=["is_locked", "is_public"])
        chat_lock.lock_now(request)   # locking closes every locked chat in this session straight away
        logger.info("Chat locked | chat_id={} user={}", chat.id, user)
        return JsonResponse({"ok": True, "locked": True})

    if not chat_lock.is_unlocked(request):
        if chat_lock.too_many_fails(user):
            return _wrong_passcode(request)
        if not chat_lock.check_passcode(user, data.get("passcode")):
            return _wrong_passcode(request)
    chat.is_locked = False
    chat.save(update_fields=["is_locked"])
    logger.info("Chat lock removed | chat_id={} user={}", chat.id, user)
    return JsonResponse({"ok": True, "locked": False})


@_json_post
def unlock_chats(request, data):
    """Enter the passcode: every locked chat opens for chat_lock.UNLOCK_SECONDS in this session."""
    user = request.user
    if not chat_lock.has_passcode(user):
        return JsonResponse({"error": _t("You haven't set a chat passcode.")}, status=400)
    if chat_lock.too_many_fails(user) or not chat_lock.check_passcode(user, data.get("passcode")):
        return _wrong_passcode(request)
    until = chat_lock.unlock(request)
    return JsonResponse({"ok": True, "until": int(until)})


@_json_post
def lock_now(request, data):
    chat_lock.lock_now(request)
    return JsonResponse({"ok": True})


@_json_post
def change_passcode(request, data):
    """Set the passcode ({new}) or change it ({current, new})."""
    user = request.user
    new = data.get("new")
    if not chat_lock.valid_passcode(new):
        return JsonResponse({"error": _t("Choose a 4-digit passcode.")}, status=400)
    if chat_lock.has_passcode(user):
        if chat_lock.too_many_fails(user) or not chat_lock.check_passcode(user, data.get("current")):
            return _wrong_passcode(request)
    chat_lock.set_passcode(user, new)
    logger.info("Chat passcode set | user={}", user)
    return JsonResponse({"ok": True})


@_json_post
def request_passcode_reset(request, data):
    if not chat_lock.has_passcode(request.user):
        return JsonResponse({"error": _t("You haven't set a chat passcode.")}, status=400)
    wait = chat_lock.reset_wait(request)
    if wait:
        return JsonResponse({"error": _t("Please wait {n}s before asking for another code.", n=wait), "retry_after": wait},
                            status=429)
    code = chat_lock.start_reset(request)
    try:
        email_users.enqueue(email=request.user.email, otp=code, lang=translation.get_language() or "en")
    except Exception:
        logger.exception("passcode reset email failed | user={}", request.user)
        chat_lock.cancel_reset(request)
        return JsonResponse({"error": _t("Failed to send email. Please try again.")}, status=500)
    return JsonResponse({"ok": True, "retry_after": chat_lock.RESET_COOLDOWN})


@_json_post
def verify_passcode_reset(request, data):
    new = data.get("new")
    if not chat_lock.valid_passcode(new):
        return JsonResponse({"error": _t("Choose a 4-digit passcode.")}, status=400)
    error = chat_lock.check_reset(request, data.get("code"))
    if error:
        return JsonResponse({"error": _t(error)}, status=400)
    chat_lock.set_passcode(request.user, new)
    until = chat_lock.unlock(request)   # they just proved it's their account
    logger.info("Chat passcode reset by email | user={}", request.user)
    return JsonResponse({"ok": True, "until": int(until)})
