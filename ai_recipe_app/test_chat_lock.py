import json
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from authentication.models import User
from integrations.models import UserIntegrations

from . import chat_lock
from .models import Chat, ChatMessage


class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="lock@example.com")
        self.client.force_login(self.user)
        self.chat = Chat.objects.create(user=self.user, title="Secret biryani")
        ChatMessage.objects.create(chat=self.chat, sender="user", content="family recipe")
        ChatMessage.objects.create(chat=self.chat, sender="bot", content="<p>the secret is saffron</p>")

    def post(self, name, data=None):
        return self.client.post(reverse(name), data=json.dumps(data or {}), content_type="application/json")

    def lock(self, passcode="1234"):
        res = self.post("lock_chat", {"chat_id": str(self.chat.id), "locked": True, "passcode": passcode})
        self.assertEqual(res.status_code, 200, res.content)
        self.chat.refresh_from_db()

    def unlock(self, passcode="1234"):
        return self.post("unlock_chats", {"passcode": passcode})


class ArchiveTests(_Base):
    def test_archive_hides_from_sidebar_and_unpins(self):
        self.chat.is_pinned = True
        self.chat.save()
        res = self.post("archive_chat", {"chat_id": str(self.chat.id), "archived": True})
        self.assertEqual(res.json(), {"ok": True, "archived": True})
        self.chat.refresh_from_db()
        self.assertTrue(self.chat.is_archived)
        self.assertFalse(self.chat.is_pinned)
        page = self.client.get(reverse("chat"))
        all_sidebar = sum((list(page.context[k]) for k in
                          ("chats_pinned", "chats_today", "chats_yesterday", "chats_week", "chats_older")), [])
        self.assertNotIn(self.chat, all_sidebar)

    def test_archived_chat_listed_in_settings_and_still_opens(self):
        self.post("archive_chat", {"chat_id": str(self.chat.id)})
        settings_page = self.client.get(reverse("settings"))
        self.assertIn(self.chat, list(settings_page.context["archived_chats"]))
        self.assertContains(self.client.get(reverse("chat-history", args=[self.chat.id])), "the secret is saffron")

    def test_unarchive(self):
        self.post("archive_chat", {"chat_id": str(self.chat.id)})
        self.post("archive_chat", {"chat_id": str(self.chat.id), "archived": False})
        self.chat.refresh_from_db()
        self.assertFalse(self.chat.is_archived)

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["ok"]))
    def test_new_message_unarchives(self, _stream):
        self.post("archive_chat", {"chat_id": str(self.chat.id)})
        res = self.post("message", {"message": "more please", "chat_id": str(self.chat.id)})
        b"".join(res.streaming_content)
        self.chat.refresh_from_db()
        self.assertFalse(self.chat.is_archived)

    def test_someone_elses_chat(self):
        other = User.objects.create_user(email="other@example.com")
        theirs = Chat.objects.create(user=other, title="Theirs")
        self.assertEqual(self.post("archive_chat", {"chat_id": str(theirs.id)}).status_code, 404)

    def test_signed_out(self):
        self.client.logout()
        self.assertEqual(self.post("archive_chat", {"chat_id": str(self.chat.id)}).status_code, 401)


class LockTests(_Base):
    def test_first_lock_needs_a_passcode(self):
        res = self.post("lock_chat", {"chat_id": str(self.chat.id), "locked": True})
        self.assertEqual(res.status_code, 400)
        self.assertTrue(res.json()["needs_passcode"])
        res = self.post("lock_chat", {"chat_id": str(self.chat.id), "locked": True, "passcode": "12a4"})
        self.assertEqual(res.status_code, 400)

    def test_passcode_is_stored_hashed(self):
        self.lock("4321")
        self.user.refresh_from_db()
        self.assertTrue(self.user.chat_passcode)
        self.assertNotIn("4321", self.user.chat_passcode)

    def test_locked_chat_shows_lock_screen_not_messages(self):
        self.lock()
        page = self.client.get(reverse("chat-history", args=[self.chat.id]))
        self.assertTemplateUsed(page, "chat_locked.html")
        self.assertNotContains(page, "the secret is saffron")
        self.assertNotContains(page, "family recipe")

    def test_locking_makes_chat_private(self):
        self.chat.is_public = True
        self.chat.save()
        self.lock()
        self.assertFalse(self.chat.is_public)
        self.assertEqual(self.client.get(reverse("public-chat", args=[self.chat.id])).status_code, 404)

    def test_unlock_opens_it(self):
        self.lock()
        res = self.unlock()
        self.assertEqual(res.status_code, 200)
        self.assertIn("until", res.json())
        self.assertContains(self.client.get(reverse("chat-history", args=[self.chat.id])), "the secret is saffron")

    def test_unlock_expires(self):
        self.lock()
        self.unlock()
        with patch("ai_recipe_app.chat_lock.time.time", return_value=10**10):
            page = self.client.get(reverse("chat-history", args=[self.chat.id]))
        self.assertTemplateUsed(page, "chat_locked.html")

    def test_wrong_passcode(self):
        self.lock()
        res = self.unlock("0000")
        self.assertEqual(res.status_code, 400)
        self.assertTemplateUsed(self.client.get(reverse("chat-history", args=[self.chat.id])), "chat_locked.html")

    def test_too_many_wrong_passcodes_blocks_even_the_right_one(self):
        self.lock()
        for _ in range(chat_lock.MAX_FAILS):
            self.unlock("0000")
        res = self.unlock("1234")
        self.assertEqual(res.status_code, 429)
        self.assertTrue(res.json()["too_many"])

    def test_locking_closes_the_session_unlock(self):
        self.lock()
        self.unlock()
        other = Chat.objects.create(user=self.user, title="Another")
        self.post("lock_chat", {"chat_id": str(other.id), "locked": True})
        self.assertTemplateUsed(self.client.get(reverse("chat-history", args=[self.chat.id])), "chat_locked.html")

    @patch("ai_recipe_app.views.stream_recipe", return_value=iter(["ok"]))
    def test_locked_chat_blocks_messages_rename_delete_share(self, stream):
        self.lock()
        cid = str(self.chat.id)
        self.assertEqual(self.post("message", {"message": "hi", "chat_id": cid}).status_code, 423)
        stream.assert_not_called()
        self.assertEqual(self.post("rename_chat", {"chat_id": cid, "title": "x"}).status_code, 423)
        self.assertEqual(self.post("delete_chat", {"chat_id": cid}).status_code, 423)
        self.assertEqual(self.post("save_bot_message", {"chat_id": cid, "content": "<p>x</p>"}).status_code, 423)
        self.assertEqual(self.post("share_chat", {"chat_id": cid, "public": True}).status_code, 423)
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.title, "Secret biryani")
        self.assertFalse(self.chat.is_public)

    def test_unlocked_session_can_rename_and_delete(self):
        self.lock()
        self.unlock()
        cid = str(self.chat.id)
        self.assertEqual(self.post("rename_chat", {"chat_id": cid, "title": "Renamed"}).status_code, 200)
        self.assertEqual(self.post("delete_chat", {"chat_id": cid}).status_code, 200)
        self.assertFalse(Chat.objects.filter(id=cid).exists())

    def test_removing_the_lock_needs_the_passcode(self):
        self.lock()
        cid = str(self.chat.id)
        self.assertEqual(self.post("lock_chat", {"chat_id": cid, "locked": False}).status_code, 400)
        self.assertEqual(self.post("lock_chat", {"chat_id": cid, "locked": False, "passcode": "1234"}).status_code, 200)
        self.chat.refresh_from_db()
        self.assertFalse(self.chat.is_locked)

    def test_second_lock_uses_existing_passcode(self):
        self.lock("1111")
        other = Chat.objects.create(user=self.user, title="Another")
        res = self.post("lock_chat", {"chat_id": str(other.id), "locked": True})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.unlock("1111").status_code, 200)

    def test_locked_chats_are_not_auto_deleted(self):
        from datetime import timedelta

        from django.utils import timezone

        from .utils import purge_expired_chats
        self.lock()
        old = timezone.now() - timedelta(days=400)
        Chat.objects.filter(pk=self.chat.pk).update(updated_at=old)
        ChatMessage.objects.filter(chat=self.chat).update(timestamp=old)
        self.user.history_retention_days = 30
        self.user.save()
        self.assertEqual(purge_expired_chats(self.user), [])

    def test_export_leaves_out_locked_messages_until_unlocked(self):
        self.lock()
        data = json.loads(self.client.get(reverse("export_data")).content)
        exported = next(c for c in data["chats"] if c["id"] == str(self.chat.id))
        self.assertTrue(exported["is_locked"])
        self.assertEqual(exported["messages"], [])
        self.unlock()
        data = json.loads(self.client.get(reverse("export_data")).content)
        exported = next(c for c in data["chats"] if c["id"] == str(self.chat.id))
        self.assertEqual(len(exported["messages"]), 2)

    def test_api_token_cannot_read_locked_chat(self):
        self.lock()
        token = UserIntegrations.for_user(self.user).rotate_api_token()
        with patch("integrations.views.can", return_value=True):
            res = self.client.get(reverse("api_v1_chat_detail", args=[self.chat.id]),
                                  HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(res.status_code, 423)


class PasscodeTests(_Base):
    def test_set_then_change(self):
        self.assertEqual(self.post("change_chat_passcode", {"new": "1111"}).status_code, 200)
        self.assertEqual(self.post("change_chat_passcode", {"new": "2222"}).status_code, 400)   # needs current
        self.assertEqual(self.post("change_chat_passcode", {"current": "1111", "new": "2222"}).status_code, 200)
        self.chat.is_locked = True
        self.chat.save()
        self.assertEqual(self.unlock("2222").status_code, 200)

    def test_reset_by_email(self):
        self.lock()
        res = self.post("request_passcode_reset")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["lock@example.com"])
        code = next(w for w in mail.outbox[0].body.split() if w.isdigit() and len(w) == 6)
        self.assertEqual(self.post("verify_passcode_reset", {"code": "000000", "new": "9999"}).status_code, 400)
        res = self.post("verify_passcode_reset", {"code": code, "new": "9999"})
        self.assertEqual(res.status_code, 200)
        self.client.post(reverse("lock_now"))
        self.assertEqual(self.unlock("9999").status_code, 200)
        self.assertEqual(self.unlock("1234").status_code, 400)

    def test_reset_has_a_cooldown(self):
        self.lock()
        self.post("request_passcode_reset")
        self.assertEqual(self.post("request_passcode_reset").status_code, 429)
        self.assertEqual(len(mail.outbox), 1)

    def test_lock_now(self):
        self.lock()
        self.unlock()
        self.post("lock_now")
        self.assertTemplateUsed(self.client.get(reverse("chat-history", args=[self.chat.id])), "chat_locked.html")
