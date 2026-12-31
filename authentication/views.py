import hashlib
import json
import uuid
import secrets
import time
from urllib.parse import urlencode
import httpx
from loguru import logger
import jwt
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.conf import settings as django_settings
from django.core import signing
from django.http import HttpResponse, JsonResponse
from django.utils import timezone, translation
from django.views.decorators.csrf import csrf_protect, csrf_exempt
from django.views.decorators.http import require_http_methods
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from ai_recipe_app.models import Chat, ChatMessage
from ai_recipe_app.utils import delete_chats, html_to_text, purge_expired_chats
from context_processors import VALID_LANGUAGES
from billing.plans import can
from integrations.models import UserIntegrations
from integrations.views import calendar_urls
from .models import EmailOTP, Notification
from .throttle import record_signin_failure, signin_blocked, take_send_slot
from .utils import email_users
from .diet import ALLERGENS, ALLERGY_OPTIONS, DIETARY_OPTIONS, DIETS, clean_avoid_list
from ui.i18n import gettext as _t

User = get_user_model()

# ── Google OAuth ──────────────────────────────────────────────
_GOOGLE_AUTH_URL     = "https://accounts.google.com/o/oauth2/auth"
_GOOGLE_TOKEN_URL    = "https://oauth2.googleapis.com/token"
_GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"

# ── Apple OAuth ───────────────────────────────────────────────
# Apple returns with a cross-site POST (response_mode=form_post), which doesn't carry the Lax session
# cookie. So: the state and nonce travel in their own signed SameSite=None cookie, the callback checks
# them and Apple's signed id_token, then hands over to a same-site GET (/auth/apple/finish/) that signs
# the person in inside their own session (keeping a referral code or a message typed signed out).
_APPLE_AUTH_URL  = "https://appleid.apple.com/auth/authorize"
_APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
_APPLE_ISSUER    = "https://appleid.apple.com"
_APPLE_COOKIE    = "apple_oauth"
_APPLE_SALT      = "authentication.apple"
_apple_jwks      = jwt.PyJWKClient(f"{_APPLE_ISSUER}/auth/keys", cache_keys=True, lifespan=3600, timeout=10)


def _apple_client_secret() -> str:
    """A short-lived ES256 JWT, signed with the .p8 key, used as Apple's client_secret."""
    now = int(time.time())
    payload = {
        "iss": django_settings.APPLE_TEAM_ID,
        "iat": now,
        "exp": now + 300,
        "aud": _APPLE_ISSUER,
        "sub": django_settings.APPLE_CLIENT_ID,
    }
    return jwt.encode(payload, django_settings.APPLE_PRIVATE_KEY, algorithm="ES256",
                      headers={"kid": django_settings.APPLE_KEY_ID})


def _apple_claims(id_token: str, nonce: str) -> dict:
    """Verify Apple's id_token (signature, issuer, audience, expiry, nonce) and return its claims."""
    key = _apple_jwks.get_signing_key_from_jwt(id_token).key
    claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=django_settings.APPLE_CLIENT_ID,
                        issuer=_APPLE_ISSUER)
    if not nonce or claims.get("nonce") != nonce:
        raise jwt.InvalidTokenError("nonce mismatch")
    return claims

def google_login(request):
    state = secrets.token_urlsafe(16)
    request.session["google_oauth_state"] = state
    params = {
        "client_id":     django_settings.GOOGLE_CLIENT_ID,
        "redirect_uri":  django_settings.GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope":         "openid email profile",
        "state":         state,
        "access_type":   "online",
    }
    return redirect(f"{_GOOGLE_AUTH_URL}?{urlencode(params)}")

def google_callback(request):
    if request.GET.get("error"):
        return redirect("/chat/")
    code  = request.GET.get("code")
    state = request.GET.get("state")
    if not code or state != request.session.pop("google_oauth_state", None):
        return redirect("/chat/")
    try:
        token_res = httpx.post(_GOOGLE_TOKEN_URL, data={
            "code":          code,
            "client_id":     django_settings.GOOGLE_CLIENT_ID,
            "client_secret": django_settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri":  django_settings.GOOGLE_REDIRECT_URI,
            "grant_type":    "authorization_code",
        }, timeout=10)
        access_token = token_res.json().get("access_token")
        if not access_token:
            return redirect("/chat/")
        userinfo = httpx.get(_GOOGLE_USERINFO_URL,
                             headers={"Authorization": f"Bearer {access_token}"},
                             timeout=10).json()
        email = userinfo.get("email")
        if not email:
            return redirect("/chat/")
        name        = userinfo.get("name", "")
        picture_url = userinfo.get("picture", "")

        user, created = User.objects.get_or_create(email=email, defaults={"name": name})

        update_fields = []
        if not user.name and name:
            user.name = name
            update_fields.append("name")

        # Save profile picture if user has no custom one (default or blank)
        is_default = not user.profile_picture or "default.png" in str(user.profile_picture)
        if picture_url and (created or is_default):
            try:
                img_res = httpx.get(picture_url, timeout=10, follow_redirects=True)
                if img_res.status_code == 200:
                    ext = "jpg"
                    fname = f"google_{user.pk}.{ext}"
                    user.profile_picture.save(fname, ContentFile(img_res.content), save=False)
                    update_fields.append("profile_picture")
            except Exception:
                pass

        if update_fields:
            user.save(update_fields=update_fields)

        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["auth_method"] = "google"
    except Exception:
        pass
    return redirect("/chat/")


def apple_login(request):
    if not django_settings.APPLE_SIGNIN_ENABLED:
        return redirect("/chat/")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    params = {
        "client_id":     django_settings.APPLE_CLIENT_ID,
        "redirect_uri":  django_settings.APPLE_REDIRECT_URI,
        "response_type": "code",
        "scope":         "name email",
        "response_mode": "form_post",
        "state":         state,
        "nonce":         nonce,
    }
    response = redirect(f"{_APPLE_AUTH_URL}?{urlencode(params)}")
    secure = request.is_secure()
    response.set_signed_cookie(_APPLE_COOKIE, json.dumps({"state": state, "nonce": nonce}), salt=_APPLE_SALT,
                               max_age=600, httponly=True, secure=secure, samesite="None" if secure else "Lax")
    return response


def _apple_cookie(request) -> dict:
    try:
        return json.loads(request.get_signed_cookie(_APPLE_COOKIE, salt=_APPLE_SALT, max_age=600))
    except Exception:
        return {}


@csrf_exempt
@require_http_methods(["POST"])
def apple_callback(request):
    """Apple's form_post: check state, swap the code for a verified id_token, then finish same-site."""
    if not django_settings.APPLE_SIGNIN_ENABLED or request.POST.get("error"):
        return redirect("/chat/")
    started = _apple_cookie(request)
    code, state = request.POST.get("code"), request.POST.get("state")
    if not code or not started.get("state") or not secrets.compare_digest(str(state), started["state"]):
        logger.warning("apple_signin | state mismatch or missing code")
        return redirect("/chat/")

    # Apple sends the name only on the very first sign-in, as a JSON form field
    name = ""
    try:
        n = json.loads(request.POST.get("user") or "{}").get("name") or {}
        name = f"{n.get('firstName', '')} {n.get('lastName', '')}".strip()[:150]
    except (json.JSONDecodeError, AttributeError):
        pass

    try:
        token_res = httpx.post(_APPLE_TOKEN_URL, data={
            "code":          code,
            "client_id":     django_settings.APPLE_CLIENT_ID,
            "client_secret": _apple_client_secret(),
            "redirect_uri":  django_settings.APPLE_REDIRECT_URI,
            "grant_type":    "authorization_code",
        }, timeout=10)
        id_token = token_res.json().get("id_token")
        if not id_token:
            logger.warning("apple_signin | token exchange failed status={}", token_res.status_code)
            return redirect("/chat/")
        claims = _apple_claims(id_token, started.get("nonce", ""))
    except Exception as exc:
        logger.warning("apple_signin | {}: {}", type(exc).__name__, exc)
        return redirect("/chat/")

    email = EmailOTP.normalise(claims.get("email"))
    if not email or str(claims.get("email_verified")).lower() != "true":
        logger.warning("apple_signin | no verified email")
        return redirect("/chat/")

    ticket = signing.dumps({"email": email, "name": name, "state": started["state"]}, salt=_APPLE_SALT)
    return redirect(f"/auth/apple/finish/?{urlencode({'t': ticket})}")


@require_http_methods(["GET"])
def apple_finish(request):
    """Same-site step after Apple's callback: sign in within the visitor's own session."""
    response = redirect("/chat/")
    response.delete_cookie(_APPLE_COOKIE, samesite="None" if request.is_secure() else "Lax")
    started = _apple_cookie(request)
    try:
        ticket = signing.loads(request.GET.get("t", ""), salt=_APPLE_SALT, max_age=120)
    except signing.BadSignature:
        return response
    # The ticket only works in the browser that started the sign-in
    if not started.get("state") or not secrets.compare_digest(str(ticket.get("state")), started["state"]):
        return response

    email, name = ticket["email"], ticket.get("name", "")
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        user = User.objects.create_user(email=email, name=name)
    elif name and not user.name:
        user.name = name
        user.save(update_fields=["name"])
    if not user.is_active:
        return response
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session["auth_method"] = "apple"
    logger.info("apple_signin | user={}", user.pk)
    return response


@csrf_protect
@require_http_methods(["POST"])
def request_otp(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid request")}, status=400)

    email = EmailOTP.normalise(data.get("email", ""))
    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"error": _t("Please enter a valid email address.")}, status=400)

    # One code a minute (and SENDS_PER_HOUR an hour) per address. code_sent tells the form a
    # code is already on its way, so it can go straight to the code step.
    wait = EmailOTP.send_wait(email)
    if wait:
        return JsonResponse({"error": _t("A code was just sent. You can ask for another in {wait}.", wait=_wait_text(wait)),
                             "retry_after": wait, "code_sent": True}, status=429)
    wait = take_send_slot(request)
    if wait:
        return JsonResponse({"error": _t("Too many codes requested. Please try again in {wait}.", wait=_wait_text(wait)),
                             "retry_after": wait}, status=429)

    # No account is created here: that happens when the code is verified (EmailOTPBackend)
    otp = EmailOTP.generate_for_email(email)
    try:
        email_users.enqueue(email=email, otp=otp.code, lang=translation.get_language() or "en")
    except Exception:
        logger.exception("request_otp | sending the code failed")
        return JsonResponse({"error": _t("Failed to send email. Please try again.")}, status=500)

    return JsonResponse({"ok": True, "retry_after": EmailOTP.SEND_COOLDOWN})


def _wait_text(seconds):
    if seconds < 60:
        return _t("{n} second", n=seconds) if seconds == 1 else _t("{n} seconds", n=seconds)
    minutes = -(-seconds // 60)
    return _t("{n} minute", n=minutes) if minutes == 1 else _t("{n} minutes", n=minutes)


@csrf_protect
@require_http_methods(["POST"])
def verify_otp(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid request")}, status=400)

    email = data.get("email", "").strip().lower()
    code = data.get("code", "").strip()

    if not email or not code:
        return JsonResponse({"error": _t("Email and code are required.")}, status=400)

    if signin_blocked(request):
        return JsonResponse({"error": _t("Too many wrong codes. Please wait 15 minutes and try again.")}, status=429)

    user = authenticate(request, email=email, otp=code)
    if user is None:
        record_signin_failure(request)
        if not EmailOTP.current_for(email):
            return JsonResponse({"error": _t("This code has expired or had too many wrong tries. Please request a new one.")}, status=400)
        return JsonResponse({"error": _t("Invalid code. Please try again.")}, status=400)

    is_new = user.last_login is None
    login(request, user)
    request.session["auth_method"] = "email"
    if is_new:
        Notification.objects.create(
            user=user,
            type="welcome",
            title=_t("Welcome to Recipe Chef! 🍳"),
            body=_t("Your personalised recipe assistant is ready. Ask me anything — from quick weeknight dinners to weekend showstoppers."),
            link="/chat/",
        )
    return JsonResponse({"ok": True, "name": user.name, "email": user.email})


@csrf_protect
@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def upload_avatar(request):
    file = request.FILES.get("avatar")
    if not file:
        return JsonResponse({"error": _t("No file provided.")}, status=400)

    allowed = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    if file.content_type not in allowed:
        return JsonResponse({"error": _t("Only JPEG, PNG, WebP or GIF images are allowed.")}, status=400)

    if file.size > 5 * 1024 * 1024:
        return JsonResponse({"error": _t("Image must be smaller than 5 MB.")}, status=400)

    user = request.user
    # Remove the old photo, but never the shared default every account starts with
    if user.profile_picture and "default.png" not in str(user.profile_picture):
        user.profile_picture.delete(save=False)

    user.profile_picture.save(file.name, file, save=True)
    return JsonResponse({"ok": True, "url": request.build_absolute_uri(user.profile_picture.url)})


CUISINE_OPTIONS = [
    ("italian",       "Italian"),
    ("indian",        "Indian"),
    ("japanese",      "Japanese"),
    ("mexican",       "Mexican"),
    ("thai",          "Thai"),
    ("mediterranean", "Mediterranean"),
    ("chinese",       "Chinese"),
    ("american",      "American"),
    ("french",        "French"),
    ("korean",        "Korean"),
]

AUTH_METHOD_LABELS = {"email": "Email code", "google": "Google", "apple": "Apple"}


@login_required()
def settings_page(request):
    integrations = UserIntegrations.for_user(request.user)
    return render(request, "settings.html", {
        "dietary_options": DIETARY_OPTIONS,
        "allergy_options": ALLERGY_OPTIONS,
        "cuisine_options":  CUISINE_OPTIONS,
        "auth_method_label": AUTH_METHOD_LABELS.get(request.session.get("auth_method"), ""),
        "chat_count":   Chat.objects.filter(user=request.user).count(),
        "shared_chats": Chat.objects.filter(user=request.user, is_public=True).order_by("-updated_at"),
        "archived_chats": Chat.objects.filter(user=request.user, is_archived=True).order_by("-updated_at"),
        "locked_chat_count": Chat.objects.filter(user=request.user, is_locked=True).count(),
        "retention_choices": User.RETENTION_CHOICES,
        "integrations": integrations,
        # Integrations are Pro: without it the buttons that turn something on are disabled
        # (turning things off still works, so someone who downgraded can tidy up)
        "integrations_locked": not can(request.user, "integrations"),
        "calendar_urls": calendar_urls(request, integrations),
        "api_base_url": request.build_absolute_uri("/integrations/api/v1/"),
        "recipe_count": ChatMessage.objects.filter(chat__user=request.user, sender="bot").count(),
    })

@csrf_protect
@require_http_methods(["POST"])
def set_theme(request):
    data = json.loads(request.body)
    theme = data.get("theme", "light")
    if theme not in ("light", "dark", "system"):
        return JsonResponse({"error": _t("Invalid theme")}, status=400)
    request.session["theme"] = theme
    return JsonResponse({"ok": True})

@csrf_protect
@require_http_methods(["POST"])
def set_language(request):
    data = json.loads(request.body)
    language = data.get("language", "English")
    if language not in VALID_LANGUAGES:
        return JsonResponse({"error": _t("Invalid language")}, status=400)
    request.session["language"] = language
    if request.user.is_authenticated and request.user.language != language:
        request.user.language = language
        request.user.save(update_fields=["language"])
    return JsonResponse({"ok": True})

VALID_FONTS = {"system", "inter", "lora", "nunito", "poppins"}

@csrf_protect
@require_http_methods(["POST"])
def set_font(request):
    data = json.loads(request.body)
    font = data.get("font", "system")
    if font not in VALID_FONTS:
        return JsonResponse({"error": _t("Invalid font")}, status=400)
    request.session["font"] = font
    return JsonResponse({"ok": True})


VALID_DIETARY  = set(DIETS)
VALID_CUISINES = {"italian", "indian", "japanese", "mexican", "thai", "mediterranean", "chinese", "american", "french", "korean"}
VALID_SKILLS   = {"beginner", "intermediate", "advanced"}


@csrf_protect
@require_http_methods(["POST"])
@login_required
def save_preferences(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    apply_preferences(request.user, data)
    return JsonResponse({"ok": True})


def apply_preferences(user, data: dict) -> None:
    """Validate and save recipe preferences (Settings and the welcome setup)."""
    dietary  = [d for d in data.get("dietary_restrictions", []) if d in VALID_DIETARY]
    allergies = [a for a in data.get("allergies", []) if a in ALLERGENS]
    cuisines = [c for c in data.get("cuisine_preferences",  []) if c in VALID_CUISINES]
    skill    = data.get("cooking_skill", "intermediate")
    try:
        servings = int(data.get("default_servings", 2))
    except (TypeError, ValueError):
        servings = 2

    if skill not in VALID_SKILLS:
        skill = "intermediate"
    servings = max(1, min(servings, 20))

    user.dietary_restrictions = dietary
    user.allergies            = allergies
    if "avoid_ingredients" in data:
        user.avoid_ingredients = clean_avoid_list(data["avoid_ingredients"])
    user.cuisine_preferences  = cuisines
    user.cooking_skill        = skill
    user.default_servings     = servings
    user.save(update_fields=["dietary_restrictions", "allergies", "avoid_ingredients", "cuisine_preferences", "cooking_skill", "default_servings"])


@csrf_protect
@require_http_methods(["POST"])
@login_required
def complete_onboarding(request):
    """Save the welcome setup (name, preferences, theme) in one go. {"skip": true} just closes it."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    user = request.user
    if not data.get("skip"):
        if "name" in data:
            user.name = " ".join(str(data["name"] or "").split())[:150]
        apply_preferences(user, data)
        if data.get("theme") in ("light", "dark", "system"):
            request.session["theme"] = data["theme"]
    user.onboarded = True
    user.save(update_fields=["name", "onboarded"])
    return JsonResponse({"ok": True, "name": user.name})


@login_required
@require_http_methods(["GET"])
def list_notifications(request):
    notifications = Notification.objects.filter(user=request.user).order_by("-created_at")[:20]
    unread_count  = Notification.objects.filter(user=request.user, is_read=False).count()
    data = [
        {
            "id":         n.id,
            "type":       n.type,
            "title":      n.title,
            "body":       n.body,
            "link":       n.link,
            "is_read":    n.is_read,
            "created_at": n.created_at.isoformat(),
        }
        for n in notifications
    ]
    return JsonResponse({"notifications": data, "unread_count": unread_count})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def mark_notification_read(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    notif_id = str(data.get("id") or "")
    if notif_id.isdigit():
        Notification.objects.filter(id=int(notif_id), user=request.user).update(is_read=True)
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def mark_all_notifications_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def save_notification_prefs(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    user = request.user
    user.notif_recipe_suggestions = bool(data.get("recipe_suggestions", user.notif_recipe_suggestions))
    user.notif_weekly_digest      = bool(data.get("weekly_digest",      user.notif_weekly_digest))
    user.notif_tips_updates       = bool(data.get("tips_updates",       user.notif_tips_updates))
    user.notif_expiry_reminders   = bool(data.get("expiry_reminders",   user.notif_expiry_reminders))
    user.save(update_fields=["notif_recipe_suggestions", "notif_weekly_digest", "notif_tips_updates", "notif_expiry_reminders"])
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def update_display_name(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    name = str(data.get("name") or "").strip()
    if len(name) > 150:
        return JsonResponse({"error": _t("Name must be 150 characters or fewer.")}, status=400)

    request.user.name = name
    request.user.save(update_fields=["name"])
    return JsonResponse({"ok": True, "name": name})


# ── Account ───────────────────────────────────────────────────

EMAIL_CHANGE_TTL_SECONDS  = 300
EMAIL_CHANGE_MAX_ATTEMPTS = 5


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


@login_required
@csrf_protect
@require_http_methods(["POST"])
def request_email_change(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    email = data.get("email", "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"error": _t("Please enter a valid email address.")}, status=400)
    if email == request.user.email.lower():
        return JsonResponse({"error": _t("That's already your email address.")}, status=400)
    if User.objects.filter(email__iexact=email).exists():
        return JsonResponse({"error": _t("That email is already in use by another account.")}, status=400)

    code = "".join(secrets.choice("0123456789") for _ in range(6))
    request.session["pending_email_change"] = {
        "email":     email,
        "code_hash": _hash_code(code),
        "expires":   time.time() + EMAIL_CHANGE_TTL_SECONDS,
        "attempts":  0,
    }
    try:
        email_users.enqueue(email=email, otp=code, lang=translation.get_language() or "en")
    except Exception:
        request.session.pop("pending_email_change", None)
        return JsonResponse({"error": _t("Failed to send email. Please try again.")}, status=500)

    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def verify_email_change(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    pending = request.session.get("pending_email_change")
    if not pending or time.time() > pending["expires"]:
        request.session.pop("pending_email_change", None)
        return JsonResponse({"error": _t("Code expired. Please request a new one.")}, status=400)

    code = data.get("code", "").strip()
    if not secrets.compare_digest(_hash_code(code), pending["code_hash"]):
        pending["attempts"] += 1
        if pending["attempts"] >= EMAIL_CHANGE_MAX_ATTEMPTS:
            request.session.pop("pending_email_change", None)
            return JsonResponse({"error": _t("Too many attempts. Please request a new code.")}, status=400)
        request.session["pending_email_change"] = pending
        return JsonResponse({"error": _t("Invalid code. Please try again.")}, status=400)

    user = request.user
    user.email = pending["email"]
    try:
        user.save(update_fields=["email"])
    except IntegrityError:
        return JsonResponse({"error": _t("That email is already in use by another account.")}, status=400)
    request.session.pop("pending_email_change", None)
    return JsonResponse({"ok": True, "email": user.email})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def sign_out_other_sessions(request):
    user = request.user
    if user.has_usable_password():
        # Rotating the password hash would wipe a real (admin) password
        return JsonResponse({"error": _t("Not available for password-based accounts.")}, status=400)
    # Session auth hashes derive from the password field, so a fresh unusable
    # password invalidates every other session; then re-sign the current one.
    user.set_unusable_password()
    user.save(update_fields=["password"])
    update_session_auth_hash(request, user)
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def delete_all_chats(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)
    if data.get("confirm") != "DELETE":
        return JsonResponse({"error": _t("Confirmation text does not match.")}, status=400)

    delete_chats(Chat.objects.filter(user=request.user))
    return JsonResponse({"ok": True})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def delete_account(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    user = request.user
    if str(data.get("confirm") or "").strip().lower() != user.email.lower():
        return JsonResponse({"error": _t("Confirmation text does not match.")}, status=400)

    delete_chats(Chat.objects.filter(user=user))
    from shopping.household import leave as leave_household
    leave_household(user)   # before delete(): hands the household and the shared pantry on to the others
    if user.profile_picture and "default.png" not in str(user.profile_picture):
        user.profile_picture.delete(save=False)
    logout(request)
    user.delete()
    return JsonResponse({"ok": True})


# ── Privacy ───────────────────────────────────────────────────

VALID_RETENTION_DAYS = {days for days, _ in User.RETENTION_CHOICES}


@login_required
@csrf_protect
@require_http_methods(["POST"])
def save_privacy_settings(request):
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    user = request.user
    update_fields = []
    if "personalization" in data:
        user.personalization_enabled = bool(data["personalization"])
        update_fields.append("personalization_enabled")
    if "retention_days" in data:
        try:
            days = int(data["retention_days"])
        except (TypeError, ValueError):
            days = -1
        if days not in VALID_RETENTION_DAYS:
            return JsonResponse({"error": _t("Invalid retention period.")}, status=400)
        user.history_retention_days = days
        update_fields.append("history_retention_days")
    if update_fields:
        user.save(update_fields=update_fields)

    deleted = purge_expired_chats(user) if "retention_days" in data else []
    return JsonResponse({"ok": True, "deleted": [str(chat_id) for chat_id in deleted]})


@login_required
@csrf_protect
@require_http_methods(["POST"])
def revoke_shared_links(request):
    """Make one shared chat (chat_id given) or all of the user's shared chats private."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _t("Invalid JSON")}, status=400)

    chats = Chat.objects.filter(user=request.user, is_public=True)
    chat_id = data.get("chat_id")
    if chat_id:
        try:
            chats = chats.filter(id=uuid.UUID(str(chat_id)))
        except ValueError:
            return JsonResponse({"error": _t("Chat not found")}, status=404)
    revoked = chats.update(is_public=False)
    return JsonResponse({"ok": True, "revoked": revoked})


@login_required
@require_http_methods(["GET"])
def export_data(request):
    user = request.user
    chats = Chat.objects.filter(user=user).prefetch_related("messages").order_by("created_at")
    from ai_recipe_app import chat_lock
    open_locked = chat_lock.is_unlocked(request)   # locked chats' messages only when the passcode was entered
    data = {
        "exported_at": timezone.now().isoformat(),
        "account": {
            "email":       user.email,
            "name":        user.name,
            "date_joined": user.date_joined.isoformat(),
        },
        "preferences": {
            "dietary_restrictions": user.dietary_restrictions,
            "allergies":            user.allergies,
            "avoid_ingredients":    user.avoid_ingredients,
            "cuisine_preferences":  user.cuisine_preferences,
            "cooking_skill":        user.cooking_skill,
            "default_servings":     user.default_servings,
            "language":             request.session.get("language", "English"),
        },
        "notifications": {
            "recipe_suggestions": user.notif_recipe_suggestions,
            "weekly_digest":      user.notif_weekly_digest,
            "tips_updates":       user.notif_tips_updates,
            "expiry_reminders":   user.notif_expiry_reminders,
        },
        "privacy": {
            "personalization_enabled": user.personalization_enabled,
            "history_retention_days":  user.history_retention_days,
        },
        "chats": [
            {
                "id":         str(chat.id),
                "title":      chat.title,
                "is_public":  chat.is_public,
                "is_pinned":  chat.is_pinned,
                "is_archived": chat.is_archived,
                "is_locked":  chat.is_locked,
                "created_at": chat.created_at.isoformat(),
                "messages": [] if chat.is_locked and not open_locked else [
                    {
                        "sender":    msg.sender,
                        "content":   msg.content if msg.sender == "user" else (msg.raw_content or html_to_text(msg.content)),
                        "image":     request.build_absolute_uri(msg.image.url) if msg.image else None,
                        "timestamp": msg.timestamp.isoformat(),
                    }
                    for msg in sorted(chat.messages.all(), key=lambda m: m.timestamp)
                ],
            }
            for chat in chats
        ],
        "shopping_lists": [
            sl.to_dict() for sl in user.shopping_lists.prefetch_related("items")
        ],
        "pantry": [p.name for p in user.pantry_items.all()],
        "saved_recipes": [
            {**recipe.to_dict(), "ingredients": recipe.ingredients.splitlines()}
            for recipe in user.saved_recipes.all()
        ],
    }
    response = HttpResponse(json.dumps(data, ensure_ascii=False, indent=2), content_type="application/json")
    filename = f"recipe-chef-export-{timezone.localdate().isoformat()}.json"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ── Notification unsubscribe (link in every notification email) ──

@csrf_exempt   # signed token instead of a session; mail apps' one-click unsubscribe POSTs here
@require_http_methods(["GET", "POST"])
def unsubscribe(request, token):
    """GET shows a confirm button (link scanners only GET); POST turns the notification type off."""
    from .notify import PREFS, read_unsubscribe_token

    parsed = read_unsubscribe_token(token)
    user = User.objects.filter(pk=parsed[0]).first() if parsed else None
    if not user:
        return render(request, "unsubscribe.html", {"state": "invalid"}, status=400)
    field = parsed[1]
    label = next(label for pref, label in PREFS.values() if pref == field)
    if request.method == "POST":
        setattr(user, field, False)
        user.save(update_fields=[field])
        return render(request, "unsubscribe.html", {"state": "done", "label": label})
    return render(request, "unsubscribe.html", {"state": "confirm", "label": label})
