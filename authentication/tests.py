import re
import json
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from django.core.cache import cache
from .backends import EmailOTPBackend
from .models import EmailOTP, Notification, User
from .throttle import CODES_PER_IP_HOUR, CODES_PER_IP_MINUTE, SIGNIN_FAILS_PER_IP


def _wrong(code):
    """A code that's surely not `code`."""
    return f"{(int(code) + 1) % 1_000_000:06d}"


# ── Model tests ──────────────────────────────────────────────────────────────

class UserModelTests(TestCase):
    def test_create_user_email_only(self):
        user = User.objects.create_user(email="test@example.com")
        self.assertEqual(user.email, "test@example.com")
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)

    def test_create_superuser(self):
        user = User.objects.create_superuser(email="admin@example.com", password="pass")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)

    def test_create_user_no_email_raises(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email="")

    def test_default_preferences(self):
        user = User.objects.create_user(email="pref@example.com")
        self.assertEqual(user.dietary_restrictions, [])
        self.assertEqual(user.cuisine_preferences, [])
        self.assertEqual(user.cooking_skill, "intermediate")
        self.assertEqual(user.default_servings, 2)
        self.assertTrue(user.notif_recipe_suggestions)
        self.assertFalse(user.notif_weekly_digest)
        self.assertTrue(user.notif_tips_updates)

    def test_email_is_username_field(self):
        self.assertEqual(User.USERNAME_FIELD, "email")


class EmailOTPModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="otp@example.com")

    def test_generate_creates_6_digit_code(self):
        otp = EmailOTP.generate_for_user(self.user)
        self.assertEqual(len(otp.code), 6)
        self.assertTrue(otp.code.isdigit())
        self.assertFalse(otp.is_used)
        self.assertEqual(otp.ttl_seconds, 300)

    def test_is_not_expired_when_fresh(self):
        otp = EmailOTP.generate_for_user(self.user)
        self.assertFalse(otp.is_expired())

    def test_is_expired_when_old(self):
        otp = EmailOTP.generate_for_user(self.user, ttl_seconds=1)
        otp.created_at = timezone.now() - timedelta(seconds=10)
        otp.save(update_fields=["created_at"])
        self.assertTrue(otp.is_expired())

    def test_str_shows_email_and_status(self):
        otp = EmailOTP.generate_for_user(self.user)
        s = str(otp)
        self.assertIn(self.user.email, s)
        self.assertIn("active", s)

    def test_str_shows_used_when_used(self):
        otp = EmailOTP.generate_for_user(self.user)
        otp.is_used = True
        otp.save()
        self.assertIn("used", str(otp))


class NotificationModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="notif@example.com")

    def test_create_notification_defaults(self):
        n = Notification.objects.create(user=self.user, type="welcome", title="Welcome!")
        self.assertFalse(n.is_read)
        self.assertIsNotNone(n.created_at)

    def test_str_representation(self):
        n = Notification.objects.create(user=self.user, type="system", title="Test")
        s = str(n)
        self.assertIn("system", s)
        self.assertIn(self.user.email, s)


# ── Backend tests ─────────────────────────────────────────────────────────────

class EmailOTPBackendTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="auth@example.com")
        self.backend = EmailOTPBackend()

    def test_valid_otp_returns_user_and_marks_used(self):
        otp = EmailOTP.generate_for_user(self.user)
        result = self.backend.authenticate(None, email="auth@example.com", otp=otp.code)
        self.assertEqual(result, self.user)
        otp.refresh_from_db()
        self.assertTrue(otp.is_used)

    def test_invalid_otp_returns_none(self):
        self.assertIsNone(
            self.backend.authenticate(None, email="auth@example.com", otp="000000")
        )

    def test_expired_otp_returns_none(self):
        otp = EmailOTP.generate_for_user(self.user, ttl_seconds=1)
        otp.created_at = timezone.now() - timedelta(seconds=10)
        otp.save(update_fields=["created_at"])
        self.assertIsNone(
            self.backend.authenticate(None, email="auth@example.com", otp=otp.code)
        )

    def test_used_otp_returns_none(self):
        otp = EmailOTP.generate_for_user(self.user)
        otp.is_used = True
        otp.save()
        self.assertIsNone(
            self.backend.authenticate(None, email="auth@example.com", otp=otp.code)
        )

    def test_new_code_cancels_older_codes(self):
        old = EmailOTP.generate_for_user(self.user)
        new = EmailOTP.generate_for_user(self.user)
        old.refresh_from_db()
        self.assertTrue(old.is_used)
        if old.code != new.code:
            self.assertIsNone(self.backend.authenticate(None, email="auth@example.com", otp=old.code))
        self.assertEqual(self.backend.authenticate(None, email="auth@example.com", otp=new.code), self.user)

    def test_code_dies_after_five_wrong_tries(self):
        otp = EmailOTP.generate_for_user(self.user)
        for _ in range(EmailOTP.MAX_ATTEMPTS):
            self.assertIsNone(self.backend.authenticate(None, email="auth@example.com", otp=_wrong(otp.code)))
        otp.refresh_from_db()
        self.assertTrue(otp.is_used)
        # Even the right code no longer works
        self.assertIsNone(self.backend.authenticate(None, email="auth@example.com", otp=otp.code))

    def test_right_code_after_a_few_wrong_tries_still_works(self):
        otp = EmailOTP.generate_for_user(self.user)
        for _ in range(EmailOTP.MAX_ATTEMPTS - 1):
            self.backend.authenticate(None, email="auth@example.com", otp=_wrong(otp.code))
        self.assertEqual(self.backend.authenticate(None, email="auth@example.com", otp=otp.code), self.user)

    def test_code_signs_in_only_once(self):
        otp = EmailOTP.generate_for_user(self.user)
        self.assertEqual(self.backend.authenticate(None, email="auth@example.com", otp=otp.code), self.user)
        self.assertIsNone(self.backend.authenticate(None, email="auth@example.com", otp=otp.code))

    def test_missing_email_returns_none(self):
        self.assertIsNone(self.backend.authenticate(None, email=None, otp="123456"))

    def test_missing_otp_returns_none(self):
        self.assertIsNone(self.backend.authenticate(None, email="auth@example.com", otp=None))

    def test_nonexistent_user_returns_none(self):
        self.assertIsNone(
            self.backend.authenticate(None, email="ghost@example.com", otp="123456")
        )

    def test_get_user_by_pk(self):
        self.assertEqual(self.backend.get_user(self.user.pk), self.user)

    def test_get_user_missing_pk_returns_none(self):
        self.assertIsNone(self.backend.get_user(999999))


# ── request_otp ───────────────────────────────────────────────────────────────

class RequestOTPViewTests(TestCase):
    def setUp(self):
        self.client = Client()

    @patch("authentication.views.email_users")
    def test_valid_email_sends_a_code_without_making_an_account(self, mock_task):
        mock_task.enqueue = MagicMock()
        response = self.client.post(
            reverse("request_otp"),
            data=json.dumps({"email": "New@Example.com"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(EmailOTP.objects.filter(email="new@example.com").exists())
        # The account only appears once the code is verified
        self.assertFalse(User.objects.filter(email="new@example.com").exists())

    @patch("authentication.views.email_users")
    def test_existing_user_gets_new_otp(self, mock_task):
        mock_task.enqueue = MagicMock()
        User.objects.create_user(email="exist@example.com")
        response = self.client.post(
            reverse("request_otp"),
            data=json.dumps({"email": "exist@example.com"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_invalid_email_returns_400(self):
        response = self.client.post(
            reverse("request_otp"),
            data=json.dumps({"email": "notanemail"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_missing_email_returns_400(self):
        response = self.client.post(
            reverse("request_otp"),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_json_returns_400(self):
        response = self.client.post(
            reverse("request_otp"),
            data="not-json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_get_not_allowed(self):
        response = self.client.get(reverse("request_otp"))
        self.assertEqual(response.status_code, 405)

    @patch("authentication.views.email_users")
    def test_email_send_failure_returns_500(self, mock_task):
        mock_task.enqueue = MagicMock(side_effect=Exception("SMTP error"))
        response = self.client.post(
            reverse("request_otp"),
            data=json.dumps({"email": "fail@example.com"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 500)
        self.assertIn("error", response.json())


@override_settings(RATE_LIMITS=True)
@patch("authentication.views.email_users")
class SendCodeLimitTests(TestCase):
    """One code a minute and EmailOTP.SENDS_PER_HOUR an hour per address; per IP,
    CODES_PER_IP_MINUTE a minute and CODES_PER_IP_HOUR an hour."""

    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def ask(self, email, ip="203.0.113.1"):
        return self.client.post(reverse("request_otp"), data=json.dumps({"email": email}),
                                content_type="application/json", HTTP_X_FORWARDED_FOR=ip)

    def age_codes(self, email, seconds):
        for otp in EmailOTP.objects.filter(email=email):
            EmailOTP.objects.filter(pk=otp.pk).update(created_at=otp.created_at - timedelta(seconds=seconds))

    def test_second_code_within_a_minute_is_refused(self, mock_task):
        self.assertEqual(self.ask("a@example.com").status_code, 200)
        response = self.ask("a@example.com", ip="198.51.100.2")   # another IP doesn't help
        self.assertEqual(response.status_code, 429)
        data = response.json()
        self.assertTrue(data["code_sent"])
        self.assertTrue(0 < data["retry_after"] <= 60)
        self.assertEqual(mock_task.enqueue.call_count, 1)
        self.assertEqual(EmailOTP.objects.filter(email="a@example.com").count(), 1)

    def test_a_minute_later_a_new_code_can_go(self, mock_task):
        self.ask("a@example.com")
        self.age_codes("a@example.com", 61)
        self.assertEqual(self.ask("a@example.com").status_code, 200)

    def test_hourly_limit_per_email(self, mock_task):
        for i in range(EmailOTP.SENDS_PER_HOUR):
            self.assertEqual(self.ask("a@example.com", ip=f"203.0.113.{i}").status_code, 200)
            self.age_codes("a@example.com", 61)
        response = self.ask("a@example.com", ip="203.0.113.99")
        self.assertEqual(response.status_code, 429)
        self.assertIn("minute", response.json()["error"])
        self.assertGreater(response.json()["retry_after"], 60)

    def test_ip_limit_per_minute(self, mock_task):
        for i in range(CODES_PER_IP_MINUTE):
            self.assertEqual(self.ask(f"u{i}@example.com").status_code, 200)
        response = self.ask("another@example.com")
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("code_sent", response.json())
        self.assertFalse(EmailOTP.objects.filter(email="another@example.com").exists())
        # A different address is unaffected
        self.assertEqual(self.ask("another@example.com", ip="198.51.100.7").status_code, 200)

    def test_ip_limit_per_hour(self, mock_task):
        with patch("authentication.throttle.time.time") as clock:
            for i in range(CODES_PER_IP_HOUR):
                clock.return_value = 1_000_000 + i * 61   # spread out so the minute limit isn't hit
                self.assertEqual(self.ask(f"u{i}@example.com").status_code, 200)
            clock.return_value = 1_000_000 + CODES_PER_IP_HOUR * 61
            self.assertEqual(self.ask("one-more@example.com").status_code, 429)

    def test_refused_requests_dont_use_up_the_ip_allowance(self, mock_task):
        self.ask("a@example.com")
        for _ in range(5):
            self.ask("a@example.com")          # refused by the email cooldown
        for i in range(CODES_PER_IP_MINUTE - 1):
            self.assertEqual(self.ask(f"u{i}@example.com").status_code, 200)


class AccountCreatedOnVerifyTests(TestCase):
    @patch("authentication.views.email_users")
    def test_account_is_made_when_the_code_is_right(self, mock_task):
        self.client.post(reverse("request_otp"), data=json.dumps({"email": "fresh@example.com"}),
                         content_type="application/json")
        code = EmailOTP.objects.get(email="fresh@example.com").code
        self.client.post(reverse("verify_otp"), data=json.dumps({"email": "fresh@example.com", "code": _wrong(code)}),
                         content_type="application/json")
        self.assertFalse(User.objects.filter(email="fresh@example.com").exists())
        response = self.client.post(reverse("verify_otp"), data=json.dumps({"email": "fresh@example.com", "code": code}),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(email="fresh@example.com").exists())
        self.assertTrue(Notification.objects.filter(user__email="fresh@example.com", type="welcome").exists())

    def test_existing_account_with_capitals_is_found_not_duplicated(self):
        user = User.objects.create_user(email="Mixed@Example.com")
        otp = EmailOTP.generate_for_email("mixed@example.com")
        response = self.client.post(reverse("verify_otp"), data=json.dumps({"email": "MIXED@example.com", "code": otp.code}),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(email__iexact="mixed@example.com").count(), 1)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)


# ── verify_otp ────────────────────────────────────────────────────────────────

class VerifyOTPViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="verify@example.com")

    def test_valid_otp_logs_in(self):
        otp = EmailOTP.generate_for_user(self.user)
        response = self.client.post(
            reverse("verify_otp"),
            data=json.dumps({"email": "verify@example.com", "code": otp.code}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["email"], "verify@example.com")

    def test_first_login_creates_welcome_notification(self):
        otp = EmailOTP.generate_for_user(self.user)
        self.client.post(
            reverse("verify_otp"),
            data=json.dumps({"email": "verify@example.com", "code": otp.code}),
            content_type="application/json",
        )
        self.assertTrue(
            Notification.objects.filter(user=self.user, type="welcome").exists()
        )

    def test_invalid_otp_returns_400(self):
        response = self.client.post(
            reverse("verify_otp"),
            data=json.dumps({"email": "verify@example.com", "code": "000000"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_missing_code_returns_400(self):
        response = self.client.post(
            reverse("verify_otp"),
            data=json.dumps({"email": "verify@example.com"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_missing_email_returns_400(self):
        response = self.client.post(
            reverse("verify_otp"),
            data=json.dumps({"code": "123456"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_json_returns_400(self):
        response = self.client.post(
            reverse("verify_otp"),
            data="bad json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


@override_settings(RATE_LIMITS=True)
class SignInThrottleTests(TestCase):
    """Wrong codes are limited per code (5 tries) and per IP address (20 per 15 minutes)."""

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="guess@example.com")

    def tearDown(self):
        cache.clear()   # the counter would otherwise block later tests from the same "IP"

    def verify(self, code, email="guess@example.com", **extra):
        return self.client.post(reverse("verify_otp"), data=json.dumps({"email": email, "code": code}),
                                content_type="application/json", **extra)

    def test_burnt_code_says_request_a_new_one(self):
        otp = EmailOTP.generate_for_user(self.user)
        for _ in range(EmailOTP.MAX_ATTEMPTS):
            response = self.verify(_wrong(otp.code))
        self.assertEqual(response.status_code, 400)
        self.assertIn("request a new one", response.json()["error"])
        self.assertEqual(self.verify(otp.code).status_code, 400)

    def test_ip_is_blocked_after_twenty_wrong_codes(self):
        for _ in range(SIGNIN_FAILS_PER_IP):
            self.verify("000000", email="nobody@example.com")
        otp = EmailOTP.generate_for_user(self.user)
        response = self.verify(otp.code)
        self.assertEqual(response.status_code, 429)
        # The block doesn't spend the code: after the wait it still works
        otp.refresh_from_db()
        self.assertEqual(otp.attempts, 0)

    def test_other_ips_are_not_blocked(self):
        for _ in range(SIGNIN_FAILS_PER_IP):
            self.verify("000000", email="nobody@example.com", HTTP_X_FORWARDED_FOR="203.0.113.9")
        otp = EmailOTP.generate_for_user(self.user)
        self.assertEqual(self.verify(otp.code, HTTP_X_FORWARDED_FOR="198.51.100.4").status_code, 200)

    def test_forwarded_for_uses_the_address_nginx_added(self):
        # A client can put anything in front; nginx appends the real address last
        for i in range(SIGNIN_FAILS_PER_IP):
            self.verify("000000", email="nobody@example.com", HTTP_X_FORWARDED_FOR=f"10.0.0.{i}, 203.0.113.9")
        self.assertEqual(self.verify("000000", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.9").status_code, 429)

    def test_successful_sign_in_is_not_counted(self):
        for _ in range(SIGNIN_FAILS_PER_IP + 1):
            otp = EmailOTP.generate_for_user(self.user)
            self.assertEqual(self.verify(otp.code).status_code, 200)
            self.client.logout()


# ── logout ────────────────────────────────────────────────────────────────────

class LogoutViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="logout@example.com")

    def test_logout_returns_ok(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_get_not_allowed(self):
        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)


# ── upload_avatar ─────────────────────────────────────────────────────────────

class UploadAvatarViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="avatar@example.com")
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_unauthenticated_redirects(self):
        response = self.client.post(reverse("upload_avatar"))
        self.assertEqual(response.status_code, 302)

    def test_no_file_returns_400(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("upload_avatar"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_invalid_file_type_returns_400(self):
        self.client.force_login(self.user)
        f = SimpleUploadedFile("test.txt", b"some text", content_type="text/plain")
        response = self.client.post(reverse("upload_avatar"), {"avatar": f})
        self.assertEqual(response.status_code, 400)
        self.assertIn("JPEG", response.json()["error"])

    def test_file_too_large_returns_400(self):
        self.client.force_login(self.user)
        large = SimpleUploadedFile(
            "big.png", b"\x89PNG" + b"\x00" * (5 * 1024 * 1024 + 1), content_type="image/png"
        )
        response = self.client.post(reverse("upload_avatar"), {"avatar": large})
        self.assertEqual(response.status_code, 400)
        self.assertIn("5 MB", response.json()["error"])

    @override_settings()
    def test_valid_png_upload(self):
        import os
        from django.conf import settings as django_settings

        django_settings.MEDIA_ROOT = self.tmp_dir
        os.makedirs(os.path.join(self.tmp_dir, "avatars"), exist_ok=True)

        # Minimal valid 1×1 PNG
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
            b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        self.client.force_login(self.user)
        f = SimpleUploadedFile("photo.png", png, content_type="image/png")
        response = self.client.post(reverse("upload_avatar"), {"avatar": f})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertIn("url", response.json())


# ── settings page ─────────────────────────────────────────────────────────────

class SettingsPageViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="settings@example.com")

    def test_authenticated_renders_settings(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("settings"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "settings.html")
        self.assertIn("dietary_options", response.context)
        self.assertIn("cuisine_options", response.context)

    def test_unauthenticated_redirects(self):
        response = self.client.get(reverse("settings"))
        self.assertEqual(response.status_code, 302)


# ── set_theme ─────────────────────────────────────────────────────────────────

class SetThemeViewTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_valid_themes(self):
        for theme in ("light", "dark", "system"):
            response = self.client.post(
                reverse("set_theme"),
                data=json.dumps({"theme": theme}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200, f"theme={theme} failed")
            self.assertTrue(response.json()["ok"])

    def test_invalid_theme_returns_400(self):
        response = self.client.post(
            reverse("set_theme"),
            data=json.dumps({"theme": "purple"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_get_not_allowed(self):
        response = self.client.get(reverse("set_theme"))
        self.assertEqual(response.status_code, 405)


# ── set_language ──────────────────────────────────────────────────────────────

class SetLanguageViewTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_all_valid_languages(self):
        for lang in ("English", "Hindi", "Spanish", "French", "Japanese"):
            response = self.client.post(
                reverse("set_language"),
                data=json.dumps({"language": lang}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200, f"language={lang} failed")
            self.assertTrue(response.json()["ok"])

    def test_invalid_language_returns_400(self):
        response = self.client.post(
            reverse("set_language"),
            data=json.dumps({"language": "Klingon"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


# ── set_font ──────────────────────────────────────────────────────────────────

class SetFontViewTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_all_valid_fonts(self):
        for font in ("system", "inter", "lora", "nunito", "poppins"):
            response = self.client.post(
                reverse("set_font"),
                data=json.dumps({"font": font}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200, f"font={font} failed")

    def test_invalid_font_returns_400(self):
        response = self.client.post(
            reverse("set_font"),
            data=json.dumps({"font": "comic-sans"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


# ── save_preferences ──────────────────────────────────────────────────────────

class SavePreferencesViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="prefs@example.com")

    def test_unauthenticated_redirects(self):
        response = self.client.post(
            reverse("save_preferences"),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

    def test_save_full_preferences(self):
        self.client.force_login(self.user)
        data = {
            "dietary_restrictions": ["vegan", "gluten-free"],
            "cuisine_preferences": ["italian", "japanese"],
            "cooking_skill": "advanced",
            "default_servings": 4,
        }
        response = self.client.post(
            reverse("save_preferences"),
            data=json.dumps(data),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.cooking_skill, "advanced")
        self.assertEqual(self.user.default_servings, 4)
        self.assertIn("vegan", self.user.dietary_restrictions)
        self.assertIn("italian", self.user.cuisine_preferences)

    def test_invalid_skill_falls_back_to_intermediate(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("save_preferences"),
            data=json.dumps({"cooking_skill": "wizard", "default_servings": 2}),
            content_type="application/json",
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.cooking_skill, "intermediate")

    def test_servings_clamped_to_max_20(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("save_preferences"),
            data=json.dumps({"cooking_skill": "beginner", "default_servings": 100}),
            content_type="application/json",
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.default_servings, 20)

    def test_servings_clamped_to_min_1(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("save_preferences"),
            data=json.dumps({"cooking_skill": "beginner", "default_servings": 0}),
            content_type="application/json",
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.default_servings, 1)

    def test_invalid_dietary_restrictions_filtered(self):
        self.client.force_login(self.user)
        self.client.post(
            reverse("save_preferences"),
            data=json.dumps({
                "dietary_restrictions": ["vegan", "invalid-diet"],
                "cooking_skill": "beginner",
                "default_servings": 2,
            }),
            content_type="application/json",
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.dietary_restrictions, ["vegan"])

    def test_invalid_json_returns_400(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("save_preferences"),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


# ── update_display_name ───────────────────────────────────────────────────────

class UpdateDisplayNameViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="name@example.com")

    def test_update_name(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("update_display_name"),
            data=json.dumps({"name": "Alice"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["name"], "Alice")
        self.user.refresh_from_db()
        self.assertEqual(self.user.name, "Alice")

    def test_name_too_long_returns_400(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("update_display_name"),
            data=json.dumps({"name": "A" * 151}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_empty_name_allowed(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("update_display_name"),
            data=json.dumps({"name": ""}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.name, "")

    def test_unauthenticated_redirects(self):
        response = self.client.post(
            reverse("update_display_name"),
            data=json.dumps({"name": "Bob"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)


# ── notifications ─────────────────────────────────────────────────────────────

class NotificationViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="notifview@example.com")
        self.notif = Notification.objects.create(
            user=self.user, type="welcome", title="Welcome!", body="Hello", link="/chat/"
        )

    def test_list_authenticated_includes_unread_count(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("list_notifications"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("notifications", data)
        self.assertIn("unread_count", data)
        self.assertEqual(data["unread_count"], 1)
        self.assertEqual(len(data["notifications"]), 1)

    def test_list_returns_required_fields(self):
        self.client.force_login(self.user)
        data = self.client.get(reverse("list_notifications")).json()
        n = data["notifications"][0]
        for field in ("id", "type", "title", "body", "link", "is_read", "created_at"):
            self.assertIn(field, n)

    def test_list_unauthenticated_redirects(self):
        response = self.client.get(reverse("list_notifications"))
        self.assertEqual(response.status_code, 302)

    def test_mark_notification_read(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("mark_notification_read"),
            data=json.dumps({"id": self.notif.id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.notif.refresh_from_db()
        self.assertTrue(self.notif.is_read)

    def test_mark_all_read(self):
        Notification.objects.create(user=self.user, type="system", title="System")
        self.client.force_login(self.user)
        self.client.post(reverse("mark_all_notifications_read"))
        unread = Notification.objects.filter(user=self.user, is_read=False).count()
        self.assertEqual(unread, 0)

    def test_mark_read_unauthenticated_redirects(self):
        response = self.client.post(
            reverse("mark_notification_read"),
            data=json.dumps({"id": self.notif.id}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

    def test_list_capped_at_20(self):
        for i in range(25):
            Notification.objects.create(user=self.user, type="system", title=f"Notif {i}")
        self.client.force_login(self.user)
        data = self.client.get(reverse("list_notifications")).json()
        self.assertLessEqual(len(data["notifications"]), 20)


# ── save_notification_prefs ───────────────────────────────────────────────────

class SaveNotificationPrefsViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="notifprefs@example.com")

    def test_save_prefs(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("save_notification_prefs"),
            data=json.dumps({
                "recipe_suggestions": False,
                "weekly_digest": True,
                "tips_updates": False,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.user.refresh_from_db()
        self.assertFalse(self.user.notif_recipe_suggestions)
        self.assertTrue(self.user.notif_weekly_digest)
        self.assertFalse(self.user.notif_tips_updates)

    def test_unauthenticated_redirects(self):
        response = self.client.post(
            reverse("save_notification_prefs"),
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

    def test_invalid_json_returns_400(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("save_notification_prefs"),
            data="bad json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


# ── Account settings ─────────────────────────────────────────────────────────

class AccountTestMixin:
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="account@example.com")
        self.client.force_login(self.user)

    def _post(self, name, body=None):
        return self.client.post(reverse(name), data=json.dumps(body or {}), content_type="application/json")


class EmailChangeViewTests(AccountTestMixin, TestCase):
    def _request_code(self, email="new@example.com"):
        with patch("authentication.views.email_users") as mock_task:
            response = self._post("request_email_change", {"email": email})
        code = mock_task.enqueue.call_args.kwargs["otp"] if mock_task.enqueue.called else None
        return response, code

    def test_change_email_with_valid_code(self):
        response, code = self._request_code()
        self.assertEqual(response.status_code, 200)
        response = self._post("verify_email_change", {"code": code})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["email"], "new@example.com")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")

    def test_code_is_sent_to_new_address(self):
        with patch("authentication.views.email_users") as mock_task:
            self._post("request_email_change", {"email": "New@Example.com"})
        self.assertEqual(mock_task.enqueue.call_args.kwargs["email"], "new@example.com")

    def test_rejects_invalid_email(self):
        response, _ = self._request_code("not-an-email")
        self.assertEqual(response.status_code, 400)

    def test_rejects_same_email(self):
        response, _ = self._request_code("ACCOUNT@example.com")
        self.assertEqual(response.status_code, 400)

    def test_rejects_email_in_use(self):
        User.objects.create_user(email="taken@example.com")
        response, _ = self._request_code("taken@example.com")
        self.assertEqual(response.status_code, 400)

    def test_wrong_code_does_not_change_email(self):
        self._request_code()
        response = self._post("verify_email_change", {"code": "000000x"})
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "account@example.com")

    def test_too_many_attempts_invalidates_code(self):
        _, code = self._request_code()
        for _ in range(5):
            self._post("verify_email_change", {"code": "bad"})
        response = self._post("verify_email_change", {"code": code})
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "account@example.com")

    def test_expired_code_rejected(self):
        _, code = self._request_code()
        session = self.client.session
        session["pending_email_change"]["expires"] = 0
        session.save()
        response = self._post("verify_email_change", {"code": code})
        self.assertEqual(response.status_code, 400)

    def test_verify_without_request_rejected(self):
        response = self._post("verify_email_change", {"code": "123456"})
        self.assertEqual(response.status_code, 400)

    def test_unauthenticated_redirects(self):
        self.client.logout()
        response = self._post("request_email_change", {"email": "x@example.com"})
        self.assertEqual(response.status_code, 302)


class SignOutOtherSessionsViewTests(AccountTestMixin, TestCase):
    def test_other_sessions_signed_out_current_kept(self):
        other = Client()
        other.force_login(self.user)
        response = self._post("sign_out_other_sessions")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get(reverse("settings")).wsgi_request.user.is_authenticated)
        self.assertFalse(other.get(reverse("settings")).wsgi_request.user.is_authenticated)

    def test_password_account_rejected(self):
        admin = User.objects.create_superuser(email="admin@example.com", password="pass")
        self.client.force_login(admin)
        response = self._post("sign_out_other_sessions")
        self.assertEqual(response.status_code, 400)
        admin.refresh_from_db()
        self.assertTrue(admin.check_password("pass"))


class DeleteAllChatsViewTests(AccountTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        from ai_recipe_app.models import Chat
        self.Chat = Chat
        Chat.objects.create(user=self.user, title="Mine")
        Chat.objects.create(user=User.objects.create_user(email="other@example.com"), title="Theirs")

    def test_deletes_only_own_chats(self):
        response = self._post("delete_all_chats", {"confirm": "DELETE"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.Chat.objects.filter(user=self.user).exists())
        self.assertEqual(self.Chat.objects.count(), 1)

    def test_requires_confirmation(self):
        response = self._post("delete_all_chats", {"confirm": "delete"})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(self.Chat.objects.filter(user=self.user).exists())


class DeleteAccountViewTests(AccountTestMixin, TestCase):
    def test_deletes_account_and_logs_out(self):
        response = self._post("delete_account", {"confirm": "Account@Example.com"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_requires_matching_email(self):
        response = self._post("delete_account", {"confirm": "wrong@example.com"})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())


class SettingsAccountContextTests(TestCase):
    def test_verify_otp_records_auth_method(self):
        user = User.objects.create_user(email="method@example.com")
        otp = EmailOTP.generate_for_user(user)
        client = Client()
        client.post(reverse("verify_otp"), data=json.dumps({"email": user.email, "code": otp.code}),
                    content_type="application/json")
        response = client.get(reverse("settings"))
        self.assertEqual(response.context["auth_method_label"], "Email code")
        self.assertEqual(response.context["chat_count"], 0)


# ── Privacy settings ─────────────────────────────────────────────────────────

class PrivacySettingsViewTests(AccountTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        from ai_recipe_app.models import Chat, ChatMessage
        self.Chat, self.ChatMessage = Chat, ChatMessage

    def _make_chat(self, title, days_ago, pinned=False, user=None):
        chat = self.Chat.objects.create(user=user or self.user, title=title, is_pinned=pinned)
        msg = self.ChatMessage.objects.create(chat=chat, sender="user", content=title)
        old = timezone.now() - timedelta(days=days_ago)
        self.Chat.objects.filter(pk=chat.pk).update(created_at=old, updated_at=old)
        self.ChatMessage.objects.filter(pk=msg.pk).update(timestamp=old)
        return chat

    def test_toggle_personalization(self):
        response = self._post("save_privacy_settings", {"personalization": False})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.personalization_enabled)

    def test_invalid_retention_rejected(self):
        response = self._post("save_privacy_settings", {"retention_days": 7})
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.history_retention_days, 0)

    def test_enabling_retention_purges_old_unpinned_chats(self):
        old     = self._make_chat("Old", 40)
        recent  = self._make_chat("Recent", 5)
        pinned  = self._make_chat("Pinned", 40, pinned=True)
        other   = self._make_chat("Other user", 40, user=User.objects.create_user(email="o@example.com"))
        response = self._post("save_privacy_settings", {"retention_days": 30})
        self.assertEqual(response.json()["deleted"], [str(old.id)])
        remaining = set(self.Chat.objects.values_list("id", flat=True))
        self.assertEqual(remaining, {recent.id, pinned.id, other.id})

    def test_recent_message_keeps_old_chat(self):
        chat = self._make_chat("Old but active", 40)
        self.ChatMessage.objects.create(chat=chat, sender="user", content="new message")
        self._post("save_privacy_settings", {"retention_days": 30})
        self.assertTrue(self.Chat.objects.filter(pk=chat.pk).exists())

    def test_chat_page_purges_once_per_day(self):
        self.user.history_retention_days = 30
        self.user.save()
        self._make_chat("Old", 40)
        self.client.get(reverse("chat"))
        self.assertFalse(self.Chat.objects.filter(user=self.user).exists())
        self._make_chat("Old again", 40)
        self.client.get(reverse("chat"))  # already purged today
        self.assertEqual(self.Chat.objects.filter(user=self.user).count(), 1)

    def test_revoke_single_link(self):
        a = self._make_chat("A", 1)
        b = self._make_chat("B", 1)
        self.Chat.objects.update(is_public=True)
        response = self._post("revoke_shared_links", {"chat_id": str(a.id)})
        self.assertEqual(response.json()["revoked"], 1)
        self.assertFalse(self.Chat.objects.get(pk=a.pk).is_public)
        self.assertTrue(self.Chat.objects.get(pk=b.pk).is_public)

    def test_revoke_all_only_affects_own_chats(self):
        self._make_chat("Mine", 1)
        theirs = self._make_chat("Theirs", 1, user=User.objects.create_user(email="t@example.com"))
        self.Chat.objects.update(is_public=True)
        self._post("revoke_shared_links")
        self.assertFalse(self.Chat.objects.filter(user=self.user, is_public=True).exists())
        self.assertTrue(self.Chat.objects.get(pk=theirs.pk).is_public)

    def test_export_contains_only_own_data(self):
        self._make_chat("My pasta", 1)
        self._make_chat("Their curry", 1, user=User.objects.create_user(email="t@example.com"))
        response = self.client.get(reverse("export_data"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment;", response["Content-Disposition"])
        data = json.loads(response.content)
        self.assertEqual(data["account"]["email"], "account@example.com")
        self.assertEqual([c["title"] for c in data["chats"]], ["My pasta"])
        self.assertEqual(data["chats"][0]["messages"][0]["content"], "My pasta")

    def test_export_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("export_data")).status_code, 302)

    def test_settings_page_lists_shared_chats(self):
        chat = self._make_chat("Shared one", 1)
        self.Chat.objects.filter(pk=chat.pk).update(is_public=True)
        response = self.client.get(reverse("settings"))
        self.assertEqual([c.title for c in response.context["shared_chats"]], ["Shared one"])
        self.assertContains(response, f"/chat/public/{chat.id}/")


# ── Scheduled notifications ──────────────────────────────────────────────────

from io import StringIO  # noqa: E402

from django.core import mail  # noqa: E402
from django.core.management import call_command  # noqa: E402


class NotificationTestCase(TestCase):
    def setUp(self):
        # The weekly digest is opt-in (off by default), so turn it on for these tests
        self.user = User.objects.create_user(email="cook@example.com", cooking_skill="beginner", notif_weekly_digest=True,
                                             cuisine_preferences=["thai"], dietary_restrictions=["vegetarian"])

    def run_command(self, *args):
        out = StringIO()
        call_command("send_notifications", *args, stdout=out)
        return out.getvalue()

    def _activity(self):
        from ai_recipe_app.models import Chat
        from cookbook.models import SavedRecipe
        from shopping.models import ShoppingItem, ShoppingList
        Chat.objects.create(user=self.user, title="Green curry")
        SavedRecipe.objects.create(user=self.user, title="Pad Thai", html="<h1>x</h1>", country="Thailand 🇹🇭", total_minutes=30)
        sl = ShoppingList.objects.create(user=self.user, name="Shop")
        ShoppingItem.objects.create(shopping_list=sl, text="Limes")


class WeeklyDigestTests(NotificationTestCase):
    def test_digest_summarises_the_week(self):
        from .notify import send_weekly_digest
        self._activity()
        notification = send_weekly_digest(self.user)
        self.assertEqual(notification.type, "weekly_digest")
        self.assertIn("1 new recipe saved", notification.body)
        self.assertIn("1 item on your shopping lists", notification.body)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["cook@example.com"])
        self.assertIn("Pad Thai", email.body)
        self.assertIn("/cookbook/", email.alternatives[0][0])
        self.assertIn("/auth/unsubscribe/", email.extra_headers["List-Unsubscribe"])
        self.assertEqual(email.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")

    def test_no_activity_no_digest(self):
        from .notify import send_weekly_digest
        self.assertIsNone(send_weekly_digest(self.user))
        self.assertEqual(len(mail.outbox), 0)

    @patch("authentication.management.commands.send_notifications.timezone.localdate")
    def test_digest_only_on_sundays(self, localdate):
        from datetime import date
        self._activity()
        localdate.return_value = date(2026, 12, 16)   # Wednesday
        self.assertIn("not Sunday", self.run_command("--kind", "digest"))
        localdate.return_value = date(2026, 12, 20)   # Sunday
        self.assertIn("digest: sent 1", self.run_command("--kind", "digest"))

    def test_opted_out_users_get_nothing(self):
        self._activity()
        self.user.notif_weekly_digest = False
        self.user.save()
        self.assertIn("digest: sent 0", self.run_command("--kind", "digest", "--force"))


@patch("ai_recipe_app.chat.llm")
class SuggestionsAndTipsTests(NotificationTestCase):
    def test_suggestions_link_into_chat(self, mock_llm):
        invoke = mock_llm.__or__.return_value.invoke
        invoke.return_value = json.dumps({"suggestions": [
            {"title": "Massaman Curry", "why": "You love Thai."},
            {"title": "Halloumi Wraps", "why": "Quick and vegetarian."},
            {"title": "Mushroom Risotto", "why": "Cosy."},
        ]})
        self._activity()
        from .notify import send_recipe_suggestions
        notification = send_recipe_suggestions(self.user)
        self.assertEqual(notification.link, "/chat/?q=Massaman%20Curry")
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("Green curry", prompt)
        self.assertIn("Dietary restrictions: Vegetarian", prompt)
        self.assertIn("http://localhost:8000/chat/?q=Halloumi%20Wraps", mail.outbox[0].body)

    def test_bad_llm_reply_sends_nothing(self, mock_llm):
        mock_llm.__or__.return_value.invoke.return_value = "Sure, here you go!"
        self._activity()
        from .notify import send_recipe_suggestions
        self.assertIsNone(send_recipe_suggestions(self.user))
        self.assertEqual(Notification.objects.count(), 0)

    def test_tip_uses_skill_level(self, mock_llm):
        invoke = mock_llm.__or__.return_value.invoke
        invoke.return_value = '{"title": "Salt your pasta water", "tip": "Make it taste like the sea."}'
        from .notify import send_weekly_tip
        notification = send_weekly_tip(self.user)
        self.assertEqual(notification.title, "💡 Salt your pasta water")
        self.assertIn("beginner home cook", invoke.call_args.args[0][0].content)

    def test_command_sends_weekly_not_daily(self, mock_llm):
        mock_llm.__or__.return_value.invoke.return_value = '{"title": "Rest your meat", "tip": "Five minutes."}'
        self.assertIn("tips: sent 1", self.run_command("--kind", "tips"))
        self.assertIn("tips: sent 0", self.run_command("--kind", "tips"))   # same week → not due
        self.user.refresh_from_db()
        self.user.tip_sent_at -= timedelta(days=7)
        self.user.save()
        self.assertIn("tips: sent 1", self.run_command("--kind", "tips"))


class UnsubscribeTests(NotificationTestCase):
    def test_get_confirms_post_turns_off(self):
        from .notify import unsubscribe_token
        url = reverse("unsubscribe", args=[unsubscribe_token(self.user, "recipe_suggestions")])
        response = self.client.get(url)
        self.assertContains(response, "Turn off “Recipe suggestions”?")
        self.user.refresh_from_db()
        self.assertTrue(self.user.notif_recipe_suggestions)   # link scanners only GET
        self.client.post(url)
        self.user.refresh_from_db()
        self.assertFalse(self.user.notif_recipe_suggestions)
        self.assertTrue(self.user.notif_tips_updates)   # other types untouched

    def test_tampered_token_rejected(self):
        response = self.client.post(reverse("unsubscribe", args=["not-a-real-token"]))
        self.assertEqual(response.status_code, 400)


class AnnouncementTests(NotificationTestCase):
    def test_sent_once_to_opted_in_users(self):
        from .models import Announcement
        User.objects.create_user(email="quiet@example.com", notif_tips_updates=False)
        Announcement.objects.create(title="Meet My Recipes", body="Save recipes to your cookbook.", link="/cookbook/")
        self.assertIn("sent to 1", self.run_command("--kind", "announcements"))
        self.assertNotIn("sent to", self.run_command("--kind", "announcements"))
        self.assertEqual([m.to for m in mail.outbox], [["cook@example.com"]])
        self.assertEqual(Notification.objects.get().type, "announcement")


# ── Allergies & avoided ingredients ───────────────────────────────────────────

class AllergyPreferencesTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="allergy@example.com")
        self.client.force_login(self.user)

    def _save(self, **data):
        return self.client.post(reverse("save_preferences"), data=json.dumps(data), content_type="application/json")

    def test_saves_valid_allergies_and_avoid_list(self):
        self._save(allergies=["peanuts", "sesame", "bogus"], avoid_ingredients=[" Coriander ", "mushrooms", "coriander", ""],
                   dietary_restrictions=["pescatarian"])
        self.user.refresh_from_db()
        self.assertEqual(self.user.allergies, ["peanuts", "sesame"])
        self.assertEqual(self.user.avoid_ingredients, ["Coriander", "mushrooms"])
        self.assertEqual(self.user.dietary_restrictions, ["pescatarian"])

    def test_avoid_list_untouched_when_not_sent(self):
        self.user.avoid_ingredients = ["olives"]
        self.user.save()
        self._save(allergies=[])
        self.user.refresh_from_db()
        self.assertEqual(self.user.avoid_ingredients, ["olives"])

    def test_clean_avoid_list_limits(self):
        from .diet import clean_avoid_list
        self.assertEqual(clean_avoid_list("a, b ,, a"), ["a", "b"])
        self.assertEqual(len(clean_avoid_list([f"item {i}" for i in range(50)])), 20)
        self.assertEqual(len(clean_avoid_list(["x" * 100])[0]), 40)
        self.assertEqual(clean_avoid_list(None), [])

    def test_settings_shows_allergy_chips(self):
        self.user.allergies = ["sesame"]
        self.user.save()
        page = self.client.get(reverse("settings")).content.decode()
        self.assertIn('data-allergy="peanuts"', page)
        self.assertRegex(page, r'data-allergy="sesame"\s+class="[^"]*pref-chip-active')

    def test_prompt_includes_allergies_only_with_personalization(self):
        from ai_recipe_app.chat import _build_system_prompt
        self.user.allergies = ["peanuts", "shellfish"]
        self.user.avoid_ingredients = ["coriander"]
        self.user.save()
        prompt = _build_system_prompt("English", user=self.user)
        self.assertIn("ALLERGIES (severe): Peanuts, Shellfish", prompt)
        self.assertIn("Ingredients they avoid: coriander", prompt)
        self.user.personalization_enabled = False
        self.assertNotIn("Peanuts", _build_system_prompt("English", user=self.user))

    def test_chat_page_carries_profile_for_warnings(self):
        self.user.allergies = ["eggs"]
        self.user.personalization_enabled = False      # warnings still apply
        self.user.save()
        page = self.client.get(reverse("chat")).content.decode()
        config = json.loads(re.search(r'<script id="diet-config" type="application/json">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(config["profile"]["allergies"], ["eggs"])
        self.assertIn("tree_nuts", config["allergens"])
        self.assertEqual(config["diets"]["vegetarian"]["groups"], ["meat"])


# ── Welcome setup for new accounts ────────────────────────────────────────────

class OnboardingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="newcook@example.com")
        self.client.force_login(self.user)

    def test_new_accounts_see_the_setup(self):
        page = self.client.get(reverse("chat")).content.decode()
        self.assertIn('id="onboarding"', page)
        self.assertIn('data-val="peanuts"', page)
        self.assertIn('data-theme-choice="dark"', page)

    def test_setup_saves_everything_once(self):
        response = self.client.post(reverse("complete_onboarding"), data=json.dumps({
            "name": "  Aashish  ", "cooking_skill": "beginner", "default_servings": 4,
            "dietary_restrictions": ["vegetarian", "bogus"], "allergies": ["sesame"],
            "cuisine_preferences": ["indian"], "avoid_ingredients": ["coriander"], "theme": "dark",
        }), content_type="application/json")
        self.assertEqual(response.json()["name"], "Aashish")
        self.user.refresh_from_db()
        self.assertTrue(self.user.onboarded)
        self.assertEqual((self.user.cooking_skill, self.user.default_servings), ("beginner", 4))
        self.assertEqual(self.user.dietary_restrictions, ["vegetarian"])
        self.assertEqual(self.user.allergies, ["sesame"])
        self.assertEqual(self.user.avoid_ingredients, ["coriander"])
        self.assertEqual(self.client.session["theme"], "dark")
        self.assertNotIn('id="onboarding"', self.client.get(reverse("chat")).content.decode())

    def test_skip_changes_nothing_but_closes_it(self):
        self.client.post(reverse("complete_onboarding"), data=json.dumps({"skip": True, "name": "Ignored"}),
                         content_type="application/json")
        self.user.refresh_from_db()
        self.assertTrue(self.user.onboarded)
        self.assertEqual(self.user.name, "")
        self.assertNotIn('id="onboarding"', self.client.get(reverse("chat")).content.decode())

    def test_plan_step_only_when_billing_is_on(self):
        with self.settings(STRIPE_SECRET_KEY="", PAID_PLANS_ENABLED=True):
            self.assertNotIn('data-step="plan"', self.client.get(reverse("chat")).content.decode())
        with self.settings(STRIPE_SECRET_KEY="sk_test_x", PAID_PLANS_ENABLED=True), \
                patch("billing.services.price_display", return_value="$5 / month"):
            page = self.client.get(reverse("chat")).content.decode()
            self.assertIn('data-step="plan"', page)
            self.assertIn('data-plan="pro"', page)

    def test_no_plan_step_while_paid_plans_are_coming_soon(self):
        with self.settings(STRIPE_SECRET_KEY="sk_test_x", PAID_PLANS_ENABLED=False):
            self.assertNotIn('data-step="plan"', self.client.get(reverse("chat")).content.decode())

    def test_new_sign_ups_get_it_existing_users_dont(self):
        # verify_otp creates the account: it starts not onboarded
        self.assertFalse(User.objects.create_user(email="fresh@example.com").onboarded)
        # signed-out visitors never see it
        self.assertNotIn('id="onboarding"', Client().get(reverse("chat")).content.decode())


class SettingsLinkVisibilityTests(TestCase):
    """The sidebar's Settings icon (collapsed rail) is only for signed-in users."""

    def test_signed_out_visitors_see_no_settings_link(self):
        from django.urls import reverse
        page = self.client.get(reverse("chat")).content.decode()
        self.assertNotIn(f'href="{reverse("settings")}"', page)

    def test_signed_in_users_do(self):
        from django.urls import reverse
        self.client.force_login(User.objects.create_user(email="cook@example.com", onboarded=True))
        page = self.client.get(reverse("chat")).content.decode()
        self.assertIn(f'href="{reverse("settings")}"', page)


class LegalPagesTests(TestCase):
    """/privacy/ and /terms/ (config/legal.py): public, and show LEGAL_NAME / LEGAL_EMAIL."""

    @override_settings(LEGAL_NAME="Test Operator", LEGAL_EMAIL="legal@example.com")
    def test_pages_are_public_and_show_the_operator(self):
        for name, heading in (("privacy", "Privacy Policy"), ("terms", "Terms of Service")):
            response = Client().get(reverse(name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, f"<h1>{heading}</h1>", html=True)
            self.assertContains(response, "Test Operator")
            self.assertContains(response, 'href="mailto:legal@example.com"')

    def test_sign_in_box_links_to_them(self):
        page = Client().get(reverse("chat")).content.decode()
        self.assertIn(f'href="{reverse("terms")}"', page)
        self.assertIn(f'href="{reverse("privacy")}"', page)


class AvatarUploadKeepsDefaultTests(TestCase):
    """Uploading a photo replaces the old one, but never deletes the shared avatars/default.png."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)

    def test_default_picture_survives_the_first_upload(self):
        import io
        import os

        from PIL import Image
        with override_settings(MEDIA_ROOT=self.media):
            os.makedirs(os.path.join(self.media, "avatars"))
            default = os.path.join(self.media, "avatars", "default.png")
            Image.new("RGB", (8, 8)).save(default)
            user = User.objects.create_user(email="avatar@example.com")
            self.assertIn("default.png", str(user.profile_picture))
            self.client.force_login(user)
            buf = io.BytesIO()
            Image.new("RGB", (32, 32), (200, 50, 80)).save(buf, "JPEG")
            photo = SimpleUploadedFile("me.jpg", buf.getvalue(), content_type="image/jpeg")
            self.assertEqual(self.client.post(reverse("upload_avatar"), {"avatar": photo}).status_code, 200)
            self.assertTrue(os.path.exists(default), "the shared default avatar was deleted")
            user.refresh_from_db()
            self.assertNotIn("default.png", str(user.profile_picture))
