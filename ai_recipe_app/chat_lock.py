"""Locked chats: rules shared by the views, the sidebar and the integrations API.

A user sets one 4-digit chat passcode (stored hashed on User.chat_passcode). A locked chat
(Chat.is_locked) shows a lock screen instead of its messages, and can't get new messages,
be renamed, deleted or shared until the passcode is entered. Entering it unlocks every locked
chat for UNLOCK_SECONDS in that browser session. MAX_FAILS wrong codes in FAIL_WINDOW blocks
further tries for the account (not per IP, so a second browser doesn't reset it); a forgotten
passcode is replaced after confirming a code emailed to the account address.
"""

import re
import secrets
import time

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.http import JsonResponse
from django.utils.crypto import salted_hmac
from ui.i18n import gettext as _t

UNLOCK_SECONDS = 15 * 60
MAX_FAILS = 5
FAIL_WINDOW = 15 * 60
RESET_TTL = 10 * 60
RESET_COOLDOWN = 60
RESET_MAX_ATTEMPTS = 5

_PASSCODE = re.compile(r"^\d{4}$")
_SESSION_UNTIL = "chat_unlock_until"
_SESSION_RESET = "chat_passcode_reset"


# ── Passcode ──────────────────────────────────────────────────

def valid_passcode(code) -> bool:
    return isinstance(code, str) and bool(_PASSCODE.match(code))


def has_passcode(user) -> bool:
    return bool(getattr(user, "chat_passcode", ""))


def set_passcode(user, code: str) -> None:
    user.chat_passcode = make_password(code)
    user.save(update_fields=["chat_passcode"])
    clear_fails(user)


def check_passcode(user, code) -> bool:
    """Compare a typed passcode, counting wrong ones towards the lockout."""
    if not has_passcode(user) or not isinstance(code, str):
        return False
    if check_password(code, user.chat_passcode):
        clear_fails(user)
        return True
    _record_fail(user)
    return False


def _fails_key(user) -> str:
    return f"chat-lock-fails:{user.pk}"


def _record_fail(user) -> None:
    key = _fails_key(user)
    if not cache.add(key, 1, FAIL_WINDOW):
        try:
            cache.incr(key)
        except ValueError:   # expired between add() and incr()
            cache.set(key, 1, FAIL_WINDOW)


def too_many_fails(user) -> bool:
    return cache.get(_fails_key(user), 0) >= MAX_FAILS


def clear_fails(user) -> None:
    cache.delete(_fails_key(user))


# ── Unlocked for this session ─────────────────────────────────

def unlock_until(request) -> float:
    """Unix time the session's unlock ends, or 0 when locked chats are closed."""
    until = request.session.get(_SESSION_UNTIL, 0)
    return until if until > time.time() else 0


def is_unlocked(request) -> bool:
    return bool(unlock_until(request))


def unlock(request) -> float:
    until = time.time() + UNLOCK_SECONDS
    request.session[_SESSION_UNTIL] = until
    return until


def lock_now(request) -> None:
    request.session.pop(_SESSION_UNTIL, None)


def blocked(chat, request) -> bool:
    """True when this chat's content must stay hidden from this request."""
    return bool(chat and chat.is_locked and not is_unlocked(request))


def locked_response():
    return JsonResponse({"error": _t("This chat is locked. Enter your chat passcode to open it."), "locked": True},
                        status=423)


# ── Forgotten passcode: email a code ──────────────────────────

def _hash(code: str) -> str:
    return salted_hmac("chat-passcode-reset", code, algorithm="sha256").hexdigest()


def reset_wait(request) -> int:
    """Seconds before another reset code may be emailed."""
    pending = request.session.get(_SESSION_RESET)
    if not pending:
        return 0
    return max(0, int(pending["sent_at"] + RESET_COOLDOWN - time.time()))


def start_reset(request) -> str:
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    request.session[_SESSION_RESET] = {
        "code_hash": _hash(code), "sent_at": time.time(), "expires": time.time() + RESET_TTL, "attempts": 0,
    }
    return code


def cancel_reset(request) -> None:
    request.session.pop(_SESSION_RESET, None)


def check_reset(request, code) -> str | None:
    """None when the emailed code is right, otherwise the error to show."""
    pending = request.session.get(_SESSION_RESET)
    if not pending or time.time() > pending["expires"]:
        cancel_reset(request)
        return _t("This code has expired. Please request a new one.")
    if not isinstance(code, str) or not secrets.compare_digest(_hash(code.strip()), pending["code_hash"]):
        pending["attempts"] += 1
        if pending["attempts"] >= RESET_MAX_ATTEMPTS:
            cancel_reset(request)
            return _t("Too many wrong tries. Please request a new code.")
        request.session[_SESSION_RESET] = pending
        return _t("Invalid code. Please try again.")
    cancel_reset(request)
    return None
