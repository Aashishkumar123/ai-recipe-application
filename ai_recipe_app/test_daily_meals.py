import json
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from authentication.models import User
from shopping.models import PantryItem

from .daily_meals import MAX_SHUFFLES
from .models import DailyMeals


def reply(*titles):
    meals = ["breakfast", "lunch", "snack", "dinner"]
    return json.dumps({"meals": [
        {"meal": m, "emoji": "🍳", "title": t, "why": "Quick and light.", "minutes": "15",
         "uses": ["eggs", "unicorn horn"], "backup": f"{t} backup"} for m, t in zip(meals, titles)]})


@patch("ai_recipe_app.chat.llm")
class TodaysMealsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="menu@example.com")
        self.user.dietary_restrictions = ["vegetarian"]
        self.user.save()
        self.client.force_login(self.user)
        PantryItem.objects.create(user=self.user, name="eggs", expires_on=timezone.localdate())
        self.url = reverse("todays_meals")
        self.day = timezone.localdate()

    def answer(self, mock_llm, text):
        invoke = mock_llm.__or__.return_value.invoke
        invoke.return_value = text
        return invoke

    def test_made_once_a_day(self, mock_llm):
        invoke = self.answer(mock_llm, reply("Poha", "Dal rice", "Chana chaat", "Paneer tikka"))
        res = self.client.get(self.url, {"day": self.day.isoformat()}).json()
        self.assertEqual([m["meal"] for m in res["meals"]], ["breakfast", "lunch", "snack", "dinner"])
        self.assertEqual(res["meals"][0]["minutes"], 15)
        self.assertEqual(res["meals"][0]["uses"], ["eggs"])   # made-up pantry items are dropped
        self.assertEqual(res["shuffles_left"], MAX_SHUFFLES)
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("Vegetarian", prompt)
        self.assertIn("Use soon (going off): eggs", prompt)
        self.client.get(self.url, {"day": self.day.isoformat()})
        self.assertEqual(invoke.call_count, 1)   # stored, not made again

    def test_new_day_avoids_last_week(self, mock_llm):
        DailyMeals.objects.create(user=self.user, day=self.day - timedelta(days=1),
                                  meals=[{"meal": "dinner", "title": "Butter paneer", "backup": "Rajma"}])
        DailyMeals.objects.create(user=self.user, day=self.day - timedelta(days=9),
                                  meals=[{"meal": "dinner", "title": "Old lasagne"}])
        invoke = self.answer(mock_llm, reply("Poha", "Dal rice", "Chaat", "Pulao"))
        self.client.get(self.url)
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("Butter paneer", prompt)
        self.assertIn("Rajma", prompt)
        self.assertNotIn("Old lasagne", prompt)

    def test_shuffle_limit(self, mock_llm):
        invoke = self.answer(mock_llm, reply("Poha", "Dal rice", "Chaat", "Pulao"))
        self.client.get(self.url)
        for left in range(MAX_SHUFFLES - 1, -1, -1):
            res = self.client.post(self.url)
            self.assertEqual(res.json()["shuffles_left"], left)
        self.assertIn("Poha", invoke.call_args.args[0][0].content)   # don't show the same set again
        self.assertEqual(self.client.post(self.url).status_code, 429)

    def test_bad_reply(self, mock_llm):
        self.answer(mock_llm, "Sure! Try poha.")
        self.assertEqual(self.client.get(self.url).status_code, 503)
        self.assertFalse(DailyMeals.objects.exists())
        mock_llm.__or__.return_value.invoke.side_effect = RuntimeError("down")
        self.assertEqual(self.client.get(self.url).status_code, 503)

    def test_day_far_from_server_date_is_ignored(self, mock_llm):
        self.answer(mock_llm, reply("Poha", "Dal rice", "Chaat", "Pulao"))
        res = self.client.get(self.url, {"day": "2001-01-01"}).json()
        self.assertEqual(res["day"], self.day.isoformat())

    def test_language_change_remakes(self, mock_llm):
        invoke = self.answer(mock_llm, reply("Poha", "Dal rice", "Chaat", "Pulao"))
        self.client.get(self.url)
        session = self.client.session
        session["language"] = "Hindi"
        session.save()
        self.client.get(self.url)
        self.assertEqual(invoke.call_count, 2)
        self.assertIn("Write in Hindi", invoke.call_args.args[0][0].content)

    def test_signed_out(self, mock_llm):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_chat_page_shows_menu_only_when_signed_in(self, mock_llm):
        self.assertContains(self.client.get(reverse("chat")), 'id="today-menu"')
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("chat")), 'id="today-menu"')
