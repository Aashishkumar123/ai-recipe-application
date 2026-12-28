import json
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from authentication.models import User

from .models import Chat, ChatMessage
from .views import CHAT_PAGE_SIZE


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="pages@example.com")
        self.client.force_login(self.user)
        self.chat = Chat.objects.create(user=self.user, title="Long chat")
        # 50 messages: user "q0", bot "a0", user "q1", ... in order
        self.msgs = []
        for i in range(25):
            self.msgs.append(ChatMessage.objects.create(chat=self.chat, sender="user", content=f"q{i}"))
            self.msgs.append(ChatMessage.objects.create(chat=self.chat, sender="bot", content=f"<p>a{i}</p>"))

    def older(self, before, chat_id=None):
        return self.client.get(reverse("older_messages"), {"chat_id": str(chat_id or self.chat.id), "before": before})


class ChatPageTests(_Base):
    def test_opens_with_the_newest_page(self):
        page = self.client.get(reverse("chat-history", args=[self.chat.id]))
        shown = page.context["chat_history"]
        self.assertEqual(len(shown), CHAT_PAGE_SIZE)
        self.assertEqual([m.id for m in shown], [m.id for m in self.msgs[-CHAT_PAGE_SIZE:]])
        self.assertEqual(page.context["chat_total"], 50)
        self.assertTrue(page.context["chat_has_older"])
        self.assertContains(page, "a24")
        self.assertNotContains(page, "<p>a0</p>")
        self.assertContains(page, 'id="older-messages"')
        self.assertContains(page, "50 messages")
        # every question is listed for the header's message menu, loaded or not
        self.assertEqual(len(page.context["chat_prompts"]), 25)

    def test_short_chat_has_no_older_link(self):
        short = Chat.objects.create(user=self.user, title="Short")
        ChatMessage.objects.create(chat=short, sender="user", content="dal")
        page = self.client.get(reverse("chat-history", args=[short.id]))
        self.assertFalse(page.context["chat_has_older"])
        self.assertNotContains(page, 'id="older-messages"')


class OlderMessagesTests(_Base):
    def test_pages_back_to_the_start(self):
        first_shown = self.msgs[-CHAT_PAGE_SIZE]
        res = self.older(first_shown.id).json()
        self.assertEqual(res["count"], CHAT_PAGE_SIZE)
        self.assertTrue(res["has_more"])
        self.assertIn("a5", res["html"])
        self.assertNotIn("a15", res["html"])   # a15 was already on the page
        self.assertIn(f'data-msg-id="{self.msgs[10].id}"', res["html"])

        res = self.older(self.msgs[10].id).json()
        self.assertEqual(res["count"], 10)
        self.assertFalse(res["has_more"])
        self.assertIn("q0", res["html"])

    def test_someone_elses_chat(self):
        other = User.objects.create_user(email="other@example.com")
        theirs = Chat.objects.create(user=other, title="Theirs")
        m = ChatMessage.objects.create(chat=theirs, sender="user", content="secret")
        self.assertEqual(self.older(m.id, chat_id=theirs.id).status_code, 404)

    def test_bad_cursor(self):
        self.assertEqual(self.older("nope").status_code, 400)
        self.assertEqual(self.client.get(reverse("older_messages"), {"chat_id": "x", "before": 1}).status_code, 404)

    def test_locked_chat(self):
        res = self.client.post(reverse("lock_chat"), data=json.dumps(
            {"chat_id": str(self.chat.id), "locked": True, "passcode": "1234"}), content_type="application/json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.older(self.msgs[-1].id).status_code, 423)

    def test_signed_out(self):
        self.client.logout()
        self.assertEqual(self.older(self.msgs[-1].id).status_code, 401)


class HistoryForModelTests(_Base):
    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["ok"]))
    def test_model_gets_the_latest_messages(self, stream):
        res = self.client.post(reverse("message"), data=json.dumps(
            {"message": "make it spicier", "chat_id": str(self.chat.id)}), content_type="application/json")
        b"".join(res.streaming_content)
        history = stream.call_args.args[2]
        self.assertEqual(len(history), 10)
        self.assertEqual(history[0].content, "q20")    # oldest of the last 10, in order
        self.assertEqual(history[-1].content, "a24")


class SidebarPagingTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from context_processors import SIDEBAR_PAGE_SIZE
        self.size = SIDEBAR_PAGE_SIZE
        self.user = User.objects.create_user(email="sidebar@example.com")
        self.client.force_login(self.user)
        now = timezone.now()
        self.chats = []
        for i in range(SIDEBAR_PAGE_SIZE + 12):   # chat 0 is the newest
            c = Chat.objects.create(user=self.user, title=f"Dish number {i}")
            Chat.objects.filter(pk=c.pk).update(created_at=now - timedelta(days=i))
            self.chats.append(c)
        self.pinned = Chat.objects.create(user=self.user, title="Pinned old one", is_pinned=True)
        Chat.objects.filter(pk=self.pinned.pk).update(created_at=now - timedelta(days=400))

    def sidebar_ids(self, page):
        return [c.id for s in page.context["sidebar_sections"] for c in s["chats"]]

    def test_page_shows_pinned_and_newest(self):
        page = self.client.get(reverse("chat"))
        self.assertEqual(self.sidebar_ids(page), [c.id for c in self.chats[:self.size]])
        self.assertIn(self.pinned, page.context["chats_pinned"])
        self.assertEqual(page.context["sidebar_more_before"], str(self.chats[self.size - 1].id))
        self.assertContains(page, 'id="sidebar-more"')
        self.assertNotContains(page, f"Dish number {self.size + 5}<")

    def test_load_more(self):
        res = self.client.get(reverse("sidebar_chats"), {"before": str(self.chats[self.size - 1].id)}).json()
        self.assertEqual([i["id"] for i in res["items"]], [str(c.id) for c in self.chats[self.size:]])
        self.assertFalse(res["has_more"])
        self.assertTrue(all(i["bucket"] == "older" for i in res["items"]))
        self.assertIn(f"Dish number {self.size + 11}", res["items"][-1]["html"])

    def test_search_finds_unloaded_chats(self):
        res = self.client.get(reverse("sidebar_chats"), {"q": f"number {self.size + 7}"}).json()
        self.assertEqual([i["id"] for i in res["items"]], [str(self.chats[self.size + 7].id)])

    def test_only_own_unarchived_unpinned(self):
        other = User.objects.create_user(email="o@example.com")
        Chat.objects.create(user=other, title="Dish number from someone else")
        Chat.objects.filter(pk=self.chats[3].pk).update(is_archived=True)
        res = self.client.get(reverse("sidebar_chats"), {"q": "dish number"}).json()
        ids = {i["id"] for i in res["items"]}
        self.assertNotIn(str(self.chats[3].id), ids)
        self.assertFalse(any("someone else" in i["html"] for i in res["items"]))
        res = self.client.get(reverse("sidebar_chats"), {"q": "pinned"}).json()
        self.assertEqual(res["items"], [])

    def test_bad_cursor_and_signed_out(self):
        self.assertEqual(self.client.get(reverse("sidebar_chats"), {"before": "nope"}).status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("sidebar_chats")).status_code, 401)
