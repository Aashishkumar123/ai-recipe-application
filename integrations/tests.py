import json
import socket
from datetime import datetime, timezone as dt_timezone
from unittest.mock import MagicMock, patch

from django.test import Client, TestCase
from django.urls import reverse

from ai_recipe_app.models import Chat, ChatMessage
from authentication.models import User
from .models import UserIntegrations
from .services import (
    WebhookURLError, _ics_fold, _plan_day_dates, parse_bot_json,
    sign_payload, validate_webhook_url,
)

PUBLIC_ADDR = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
PRIVATE_ADDR = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

MEAL_PLAN = {
    "mode": "meal_plan",
    "title": "2-Day Meal Plan",
    "days": [
        {"day": "Wednesday", "breakfast": {"name": "Oats", "note": "quick and easy"},
         "dinner": {"name": "Dal, rice", "note": "warm and filling"}},
        {"day": "Thursday", "lunch": {"name": "Caesar salad", "note": "light and fresh"}},
    ],
}
RECIPE = {"mode": "recipe", "title": "Pasta", "ingredients": [], "steps": []}


def _response(status=200, payload=None):
    res = MagicMock()
    res.status_code = status
    res.reason_phrase = "OK" if status == 200 else "Error"
    res.json.return_value = payload or {}
    return res


class IntegrationTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="int@example.com")
        self.client.force_login(self.user)
        self.chat = Chat.objects.create(user=self.user, title="Plans")

    def _post(self, name, body=None):
        return self.client.post(reverse(name), data=json.dumps(body or {}), content_type="application/json")

    def _bot_message(self, data, fenced=False):
        raw = json.dumps(data)
        if fenced:
            raw = f"```json\n{raw}\n```"
        return ChatMessage.objects.create(chat=self.chat, sender="bot", content="<p>x</p>", raw_content=raw)


# ── Services ─────────────────────────────────────────────────────────────────

class ServiceTests(TestCase):
    def test_parse_bot_json_handles_fences_and_garbage(self):
        self.assertEqual(parse_bot_json('```json\n{"mode": "recipe"}\n```'), {"mode": "recipe"})
        self.assertIsNone(parse_bot_json("# Markdown recipe"))
        self.assertIsNone(parse_bot_json("[1, 2]"))

    def test_plan_days_map_to_next_matching_weekday(self):
        monday = datetime(2026, 12, 14).date()
        dates = _plan_day_dates([{"day": "Wednesday"}, {"day": "Thursday"}, {"day": "Monday"}], monday)
        self.assertEqual([d.isoformat() for d in dates], ["2026-12-16", "2026-12-17", "2026-12-21"])

    def test_plan_days_without_weekday_are_consecutive(self):
        start = datetime(2026, 12, 14).date()
        dates = _plan_day_dates([{"day": "Day 1"}, {"day": "Day 2"}], start)
        self.assertEqual([d.isoformat() for d in dates], ["2026-12-14", "2026-12-15"])

    def test_ics_fold_limits_line_length(self):
        folded = _ics_fold("SUMMARY:" + "🍽️ Long dish name " * 10)
        for line in folded.split("\r\n"):
            self.assertLessEqual(len(line.encode()), 75)

    def test_webhook_url_must_be_public_https(self):
        with self.assertRaises(WebhookURLError):
            validate_webhook_url("http://example.com/hook")
        with patch("integrations.services.socket.getaddrinfo", return_value=PRIVATE_ADDR):
            with self.assertRaises(WebhookURLError):
                validate_webhook_url("https://internal.example.com/hook")
        with patch("integrations.services.socket.getaddrinfo", return_value=PUBLIC_ADDR):
            self.assertEqual(validate_webhook_url("https://hooks.example.com/x"), "https://hooks.example.com/x")

    def test_sign_payload(self):
        self.assertTrue(sign_payload("secret", b"{}").startswith("sha256="))


# ── Calendar ─────────────────────────────────────────────────────────────────

class CalendarTests(IntegrationTestCase):
    def test_enable_returns_urls_and_feed_lists_meal_plans(self):
        msg = self._bot_message(MEAL_PLAN, fenced=True)
        ChatMessage.objects.filter(pk=msg.pk).update(timestamp=datetime(2026, 12, 14, 12, tzinfo=dt_timezone.utc))
        self._bot_message(RECIPE)
        urls = self._post("integrations_calendar", {"action": "enable"}).json()["urls"]
        self.assertTrue(urls["webcal"].startswith("webcal://"))

        self.client.logout()  # feed is authenticated by its secret URL only
        response = self.client.get(urls["https"].replace("http://testserver", ""))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
        body = response.content.decode()
        self.assertEqual(body.count("BEGIN:VEVENT"), 2)
        self.assertIn("DTSTART;VALUE=DATE:20261216", body)
        self.assertIn("SUMMARY:🍽️ Oats · Dal\\, rice", body)

    def test_regenerate_invalidates_old_url(self):
        old = self._post("integrations_calendar", {"action": "enable"}).json()["urls"]["https"]
        self._post("integrations_calendar", {"action": "regenerate"})
        self.assertEqual(self.client.get(old.replace("http://testserver", "")).status_code, 404)

    def test_disable(self):
        self._post("integrations_calendar", {"action": "enable"})
        self.assertEqual(self._post("integrations_calendar", {"action": "disable"}).json()["urls"], {})
        self.assertEqual(UserIntegrations.for_user(self.user).calendar_token, "")

    def test_unknown_token_404(self):
        self.assertEqual(self.client.get("/integrations/calendar/nope.ics").status_code, 404)


# ── Todoist ──────────────────────────────────────────────────────────────────

class TodoistTests(IntegrationTestCase):
    @patch("integrations.services.httpx.request")
    def test_connect_validates_token(self, mock_request):
        mock_request.return_value = _response(payload={"full_name": "Asha"})
        response = self._post("integrations_todoist_connect", {"token": "abc"})
        self.assertEqual(response.json()["account"], "Asha")
        integration = UserIntegrations.for_user(self.user)
        self.assertEqual(integration.todoist_token, "abc")
        self.assertEqual(mock_request.call_args.kwargs["headers"]["Authorization"], "Bearer abc")

    @patch("integrations.services.httpx.request")
    def test_connect_rejects_bad_token(self, mock_request):
        mock_request.return_value = _response(status=401)
        response = self._post("integrations_todoist_connect", {"token": "bad"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(UserIntegrations.for_user(self.user).todoist_token, "")

    @patch("integrations.services.httpx.request")
    def test_send_creates_parent_and_subtasks(self, mock_request):
        UserIntegrations.objects.create(user=self.user, todoist_token="abc")
        mock_request.return_value = _response(payload={"id": "parent-1"})
        response = self._post("integrations_todoist_send", {"title": "Pasta", "items": ["200 g spaghetti", "2 eggs", " "]})
        self.assertEqual(response.json()["added"], 2)
        bodies = [c.kwargs["json"] for c in mock_request.call_args_list]
        self.assertEqual(bodies[0], {"content": "🛒 Pasta"})
        self.assertEqual(bodies[1], {"content": "200 g spaghetti", "parent_id": "parent-1"})

    def test_send_requires_connection(self):
        response = self._post("integrations_todoist_send", {"title": "Pasta", "items": ["x"]})
        self.assertEqual(response.status_code, 400)

    def test_disconnect(self):
        UserIntegrations.objects.create(user=self.user, todoist_token="abc", todoist_account="Asha")
        self._post("integrations_todoist_disconnect")
        self.assertEqual(UserIntegrations.for_user(self.user).todoist_token, "")

    @patch("integrations.services.httpx.request")
    def test_chat_page_flags_connection(self, mock_request):
        self.assertFalse(self.client.get(reverse("chat")).context["todoist_connected"])
        UserIntegrations.objects.create(user=self.user, todoist_token="abc")
        self.assertTrue(self.client.get(reverse("chat")).context["todoist_connected"])


# ── Webhooks ─────────────────────────────────────────────────────────────────

@patch("integrations.services.socket.getaddrinfo", return_value=PUBLIC_ADDR)
class WebhookTests(IntegrationTestCase):
    def test_save_generates_secret(self, _dns):
        response = self._post("integrations_webhook_save", {"url": "https://hooks.example.com/x"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["secret"]), 48)

    def test_save_rejects_private_host(self, dns):
        dns.return_value = PRIVATE_ADDR
        response = self._post("integrations_webhook_save", {"url": "https://localhost/x"})
        self.assertEqual(response.status_code, 400)

    @patch("integrations.services.httpx.post")
    def test_saved_recipe_is_delivered_signed(self, mock_post, _dns):
        mock_post.return_value = _response()
        UserIntegrations.objects.create(user=self.user, webhook_url="https://hooks.example.com/x", webhook_secret="s3cret")
        self._post("save_bot_message", {"chat_id": str(self.chat.id), "content": "<p>x</p>", "markdown": json.dumps(RECIPE)})
        self.assertEqual(mock_post.call_count, 1)
        kwargs = mock_post.call_args.kwargs
        body = json.loads(kwargs["content"])
        self.assertEqual(body["event"], "recipe.created")
        self.assertEqual(body["data"]["content"]["title"], "Pasta")
        self.assertEqual(kwargs["headers"]["X-RecipeChef-Signature"], sign_payload("s3cret", kwargs["content"]))
        self.assertFalse(kwargs["follow_redirects"])
        self.assertEqual(UserIntegrations.for_user(self.user).webhook_last_status, "200 OK")

    @patch("integrations.services.httpx.post")
    def test_follow_up_answers_are_not_delivered(self, mock_post, _dns):
        UserIntegrations.objects.create(user=self.user, webhook_url="https://hooks.example.com/x", webhook_secret="s")
        self._post("save_bot_message", {"chat_id": str(self.chat.id), "content": "<p>x</p>",
                                        "markdown": json.dumps({"mode": "followup", "answer": "Yes"})})
        mock_post.assert_not_called()

    @patch("integrations.services.httpx.post")
    def test_test_event(self, mock_post, _dns):
        mock_post.return_value = _response()
        UserIntegrations.objects.create(user=self.user, webhook_url="https://hooks.example.com/x", webhook_secret="s")
        response = self._post("integrations_webhook_test")
        self.assertTrue(response.json()["ok"])
        self.assertEqual(json.loads(mock_post.call_args.kwargs["content"])["event"], "ping")

    def test_delete(self, _dns):
        UserIntegrations.objects.create(user=self.user, webhook_url="https://hooks.example.com/x", webhook_secret="s")
        self._post("integrations_webhook_delete")
        integration = UserIntegrations.for_user(self.user)
        self.assertEqual((integration.webhook_url, integration.webhook_secret), ("", ""))


# ── API token ────────────────────────────────────────────────────────────────

class ApiTokenTests(IntegrationTestCase):
    def _get(self, url, token=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return Client().get(url, **headers)

    def test_token_stored_hashed_and_grants_read_access(self):
        token = self._post("integrations_api_token", {"action": "generate"}).json()["token"]
        integration = UserIntegrations.for_user(self.user)
        self.assertNotEqual(integration.api_token_hash, token)
        self._bot_message(RECIPE)
        ChatMessage.objects.create(chat=self.chat, sender="user", content="pasta please")

        chats = self._get(reverse("api_v1_chats"), token).json()["chats"]
        self.assertEqual([c["title"] for c in chats], ["Plans"])
        detail = self._get(reverse("api_v1_chat_detail", args=[self.chat.id]), token).json()
        self.assertEqual(len(detail["messages"]), 2)
        recipes = self._get(reverse("api_v1_recipes"), token).json()["recipes"]
        self.assertEqual(recipes[0]["content"]["title"], "Pasta")

    def test_missing_or_revoked_token_rejected(self):
        self.assertEqual(self._get(reverse("api_v1_chats")).status_code, 401)
        token = self._post("integrations_api_token", {"action": "generate"}).json()["token"]
        self._post("integrations_api_token", {"action": "revoke"})
        self.assertEqual(self._get(reverse("api_v1_chats"), token).status_code, 401)

    def test_regenerate_invalidates_previous_token(self):
        old = self._post("integrations_api_token", {"action": "generate"}).json()["token"]
        self._post("integrations_api_token", {"action": "generate"})
        self.assertEqual(self._get(reverse("api_v1_chats"), old).status_code, 401)

    def test_cannot_read_other_users_chat(self):
        other = User.objects.create_user(email="other@example.com")
        other_chat = Chat.objects.create(user=other, title="Secret")
        token = self._post("integrations_api_token", {"action": "generate"}).json()["token"]
        self.assertEqual(self._get(reverse("api_v1_chat_detail", args=[other_chat.id]), token).status_code, 404)


class SettingsPageTests(IntegrationTestCase):
    def test_settings_page_renders_integrations(self):
        response = self.client.get(reverse("settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="panel-integrations"')
        self.assertEqual(response.context["calendar_urls"], {})

    def test_without_pro_the_start_buttons_are_disabled(self):
        from django.test import override_settings
        with override_settings(STRIPE_SECRET_KEY="sk_test_x"):   # billing on, user on the free trial
            response = self.client.get(reverse("settings"))
        self.assertTrue(response.context["integrations_locked"])
        html = response.content.decode()
        for el in ('id="calendar-enable-btn"', 'id="todoist-connect-btn"', 'id="todoist-token"', 'id="webhook-url"',
                   'id="webhook-save-btn"', 'id="webhook-test-btn"', 'id="api-token-generate-btn"'):
            tag = html[html.index(el):html.index(">", html.index(el))]
            self.assertIn("disabled", tag, el)
        # turning things off still works after a downgrade
        tag = html[html.index('id="api-token-revoke-btn"'):]
        self.assertNotIn("disabled", tag[:tag.index(">")])
        self.assertContains(response, "Upgrade to Pro")

    def test_pro_or_billing_off_is_not_locked(self):
        response = self.client.get(reverse("settings"))   # billing off in tests: everyone has every feature
        self.assertFalse(response.context["integrations_locked"])
        self.assertNotContains(response, 'title="Part of Pro"')
