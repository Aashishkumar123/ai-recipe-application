import json
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from langchain_core.messages import AIMessage, HumanMessage

from authentication.models import User

from .models import Chat, ChatMessage
from .views import MAX_HISTORY_CHARS, temporary_history


class TemporaryChatTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="temp@example.com")
        self.client.force_login(self.user)

    def send(self, payload):
        res = self.client.post(reverse("message"), data=json.dumps(payload), content_type="application/json")
        body = b"".join(res.streaming_content).decode() if res.status_code == 200 else res.content.decode()
        return res, body

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_nothing_is_saved(self, _stream):
        res, body = self.send({"message": "Secret dal", "temporary": True})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Chat.objects.exists())
        self.assertFalse(ChatMessage.objects.exists())
        self.assertNotIn("chat_id", body)   # so the page never pushes a URL or saves the reply

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_history_from_the_page_reaches_the_model(self, stream):
        self.send({"message": "make it spicier", "temporary": True,
                   "history": [{"role": "user", "content": "Dal"}, {"role": "bot", "content": "Here's dal"}]})
        history = stream.call_args.args[2]
        self.assertEqual([type(m) for m in history], [HumanMessage, AIMessage])
        self.assertEqual(history[1].content, "Here's dal")

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_chat_id_is_ignored(self, stream):
        chat = Chat.objects.create(user=self.user, title="Saved one")
        self.send({"message": "x", "temporary": True, "chat_id": str(chat.id)})
        self.assertEqual(chat.messages.count(), 0)

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_still_counts_towards_limits(self, _stream):
        with patch("ai_recipe_app.views.record_recipe") as record:
            self.send({"message": "x", "temporary": True})
        record.assert_called_once()

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_signed_out_flag_is_ignored(self, _stream):
        self.client.logout()
        res, _ = self.send({"message": "x", "temporary": True})
        self.assertEqual(res.status_code, 200)

    def test_history_is_trimmed_and_cleaned(self):
        raw = [{"role": "user", "content": "a" * (MAX_HISTORY_CHARS + 50)}] + \
              [{"role": "bot", "content": f"t{i}"} for i in range(20)] + \
              ["junk", {"role": "user"}, {"role": "user", "content": "   "}]
        history = temporary_history(raw)
        self.assertLessEqual(len(history), 10)
        self.assertTrue(all(m.content.strip() for m in history))
        self.assertEqual(len(temporary_history([{"role": "user", "content": "a" * 9000}])[0].content), MAX_HISTORY_CHARS)
        self.assertEqual(temporary_history("nope"), [])

    def test_temporary_link_starts_in_temporary_mode(self):
        page = self.client.get(reverse("chat") + "?incognito=1")
        self.assertTrue(page.context["start_temporary"])
        self.assertContains(page, 'id="temp-chat-btn"')
        self.assertFalse(self.client.get(reverse("chat")).context["start_temporary"])


class TemporaryChatLoggingTests(TestCase):
    """What a temporary chat asks or gets back never reaches the logs."""

    def setUp(self):
        self.client.force_login(User.objects.create_user(email="templog@example.com"))

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["Hi"]))
    def test_view_streams_privately(self, stream):
        res = self.client.post(reverse("message"), data=json.dumps({"message": "Secret dal", "temporary": True}),
                               content_type="application/json")
        b"".join(res.streaming_content)
        self.assertTrue(stream.call_args.kwargs["private"])

    def test_stream_recipe_private_logs_no_text(self):
        from loguru import logger

        from . import chat
        lines = []
        sink = logger.add(lines.append, level="DEBUG")
        fake = patch.object(chat, "llm")
        try:
            with fake as llm:
                llm.__or__.return_value.stream.return_value = iter(["reply text"])
                list(chat.stream_recipe("Secret dal", "English", [HumanMessage(content="earlier secret")], private=True))
        finally:
            logger.remove(sink)
        logged = "".join(str(line) for line in lines)
        for secret in ("Secret dal", "earlier secret", "reply text"):
            self.assertNotIn(secret, logged)
        self.assertIn("(temporary)", logged)
