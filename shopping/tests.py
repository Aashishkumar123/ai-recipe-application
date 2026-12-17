import json
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse

from authentication.models import User
from .models import ShoppingItem, ShoppingList


class ShoppingTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="shop@example.com")
        self.client.force_login(self.user)

    def _post(self, name, body=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), data=json.dumps(body or {}), content_type="application/json")

    def _make_list(self, name="Groceries", items=(), user=None):
        sl = ShoppingList.objects.create(user=user or self.user, name=name)
        for i, text in enumerate(items):
            ShoppingItem.objects.create(shopping_list=sl, text=text, position=i)
        return sl


class ListCrudTests(ShoppingTestCase):
    def test_create_with_items_and_list_them(self):
        response = self._post("shopping_create_list", {"name": "  Weekly   shop ", "items": ["Milk", "", "Eggs"]})
        data = response.json()
        self.assertEqual(data["list"]["name"], "Weekly shop")
        self.assertEqual([i["text"] for i in data["list"]["items"]], ["Milk", "Eggs"])
        self.assertEqual(data["added"], 2)

        lists = self.client.get(reverse("shopping_lists")).json()["lists"]
        self.assertEqual([sl["name"] for sl in lists], ["Weekly shop"])

    def test_create_defaults_name(self):
        self.assertEqual(self._post("shopping_create_list").json()["list"]["name"], "Shopping list")

    def test_rename(self):
        sl = self._make_list()
        self.assertEqual(self._post("shopping_rename_list", {"name": "Party"}, list_id=sl.id).json()["list"]["name"], "Party")
        self.assertEqual(self._post("shopping_rename_list", {"name": "  "}, list_id=sl.id).status_code, 400)

    def test_delete_cascades_items(self):
        sl = self._make_list(items=["Milk"])
        self._post("shopping_delete_list", list_id=sl.id)
        self.assertFalse(ShoppingList.objects.exists())
        self.assertFalse(ShoppingItem.objects.exists())

    def test_lists_are_private(self):
        theirs = self._make_list(user=User.objects.create_user(email="other@example.com"), items=["Secret"])
        self.assertEqual(self.client.get(reverse("shopping_lists")).json()["lists"], [])
        self.assertEqual(self._post("shopping_rename_list", {"name": "x"}, list_id=theirs.id).status_code, 404)
        self.assertEqual(self._post("shopping_add_items", {"items": ["x"]}, list_id=theirs.id).status_code, 404)
        item = theirs.items.first()
        self.assertEqual(self._post("shopping_update_item", {"checked": True}, item_id=item.id).status_code, 404)
        self.assertEqual(self._post("shopping_delete_item", item_id=item.id).status_code, 404)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("shopping_lists")).status_code, 302)
        self.assertEqual(self._post("shopping_create_list", {"name": "x"}).status_code, 302)

    def test_invalid_json(self):
        response = self.client.post(reverse("shopping_create_list"), data="nope", content_type="application/json")
        self.assertEqual(response.status_code, 400)


class ItemTests(ShoppingTestCase):
    def test_add_skips_unchecked_duplicates_case_insensitively(self):
        sl = self._make_list(items=["200 g spaghetti"])
        data = self._post("shopping_add_items", {"items": ["200 G Spaghetti", "2 eggs", "2 eggs"]}, list_id=sl.id).json()
        self.assertEqual((data["added"], data["skipped"]), (1, 2))
        self.assertEqual([i["text"] for i in data["list"]["items"]], ["200 g spaghetti", "2 eggs"])

    def test_checked_duplicate_can_be_added_again(self):
        sl = self._make_list(items=["Milk"])
        sl.items.update(checked=True)
        data = self._post("shopping_add_items", {"items": ["Milk"]}, list_id=sl.id).json()
        self.assertEqual(data["added"], 1)

    def test_add_requires_items(self):
        sl = self._make_list()
        self.assertEqual(self._post("shopping_add_items", {"items": []}, list_id=sl.id).status_code, 400)

    def test_check_moves_item_to_bottom(self):
        sl = self._make_list(items=["Milk", "Eggs", "Bread"])
        milk = sl.items.get(text="Milk")
        data = self._post("shopping_update_item", {"checked": True}, item_id=milk.id).json()
        self.assertEqual([(i["text"], i["checked"]) for i in data["list"]["items"]],
                         [("Eggs", False), ("Bread", False), ("Milk", True)])

    def test_edit_text(self):
        sl = self._make_list(items=["Milk"])
        item = sl.items.get()
        self.assertEqual(self._post("shopping_update_item", {"text": "Oat milk"}, item_id=item.id).json()["list"]["items"][0]["text"], "Oat milk")
        self.assertEqual(self._post("shopping_update_item", {"text": ""}, item_id=item.id).status_code, 400)

    def test_delete_item(self):
        sl = self._make_list(items=["Milk", "Eggs"])
        data = self._post("shopping_delete_item", item_id=sl.items.get(text="Milk").id).json()
        self.assertEqual([i["text"] for i in data["list"]["items"]], ["Eggs"])

    def test_clear_checked(self):
        sl = self._make_list(items=["Milk", "Eggs"])
        sl.items.filter(text="Milk").update(checked=True)
        data = self._post("shopping_clear_checked", list_id=sl.id).json()
        self.assertEqual([i["text"] for i in data["list"]["items"]], ["Eggs"])

    def test_item_change_bumps_list_to_top(self):
        older = self._make_list("Older", items=["Milk"])
        self._make_list("Newer")
        self._post("shopping_update_item", {"checked": True}, item_id=older.items.get().id)
        lists = self.client.get(reverse("shopping_lists")).json()["lists"]
        self.assertEqual([sl["name"] for sl in lists], ["Older", "Newer"])


class IntegrationPointTests(ShoppingTestCase):
    def test_export_includes_shopping_lists(self):
        self._make_list(items=["Milk"])
        data = json.loads(self.client.get(reverse("export_data")).content)
        self.assertEqual(data["shopping_lists"][0]["items"][0]["text"], "Milk")

    def test_sidebar_renders_tabs_and_script_for_signed_in_users(self):
        response = self.client.get(reverse("chat"))
        self.assertContains(response, 'data-sidebar-tab="lists"')
        self.assertContains(response, "lists.js")
        self.client.logout()
        response = self.client.get(reverse("chat"))
        self.assertNotContains(response, 'data-sidebar-tab="lists"')
        self.assertNotContains(response, "lists.js")


PLAN = {
    "title": "3-Day Meal Plan",
    "days": [
        {"day": "Monday", "breakfast": "Greek yogurt bowl", "dinner": "Chicken curry"},
        {"day": "Tuesday", "lunch": "Chickpea salad", "dinner": "Chicken curry"},
        {"day": "", "breakfast": ""},          # empty row is dropped
        "not a dict",
    ],
}


@patch("ai_recipe_app.chat.llm")
class MealPlanItemsTests(ShoppingTestCase):
    def _llm_returns(self, mock_llm, text):
        mock_llm.__or__.return_value.invoke.return_value = text
        return mock_llm.__or__.return_value.invoke

    def test_returns_merged_items(self, mock_llm):
        invoke = self._llm_returns(mock_llm, '```json\n{"items": ["3 onions", " 500 g chicken thighs ", ""]}\n```')
        response = self._post("shopping_meal_plan_items", PLAN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], ["3 onions", "500 g chicken thighs"])
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("Monday: breakfast: Greek yogurt bowl; dinner: Chicken curry", prompt)
        self.assertIn("Tuesday: lunch: Chickpea salad; dinner: Chicken curry", prompt)
        self.assertNotIn("not a dict", prompt)

    def test_uses_default_servings_language_and_diet(self, mock_llm):
        self.user.default_servings = 4
        self.user.dietary_restrictions = ["vegan"]
        self.user.save()
        session = self.client.session
        session["language"] = "Spanish"
        session.save()
        invoke = self._llm_returns(mock_llm, '{"items": ["tofu"]}')
        data = self._post("shopping_meal_plan_items", PLAN).json()
        self.assertEqual(data["servings"], 4)
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("for 4 people", prompt)
        self.assertIn("Write every item in Spanish", prompt)
        self.assertIn("Dietary restrictions to respect: Vegan", prompt)

    def test_diet_omitted_when_personalization_off(self, mock_llm):
        self.user.dietary_restrictions = ["vegan"]
        self.user.personalization_enabled = False
        self.user.save()
        invoke = self._llm_returns(mock_llm, '{"items": ["eggs"]}')
        self._post("shopping_meal_plan_items", PLAN)
        self.assertNotIn("Dietary restrictions", invoke.call_args.args[0][0].content)

    def test_unparseable_llm_reply(self, mock_llm):
        self._llm_returns(mock_llm, "Sure! Here is your list: onions, rice")
        response = self._post("shopping_meal_plan_items", PLAN)
        self.assertEqual(response.status_code, 502)

    def test_llm_failure(self, mock_llm):
        mock_llm.__or__.return_value.invoke.side_effect = RuntimeError("boom")
        self.assertEqual(self._post("shopping_meal_plan_items", PLAN).status_code, 502)

    def test_empty_plan_rejected(self, mock_llm):
        response = self._post("shopping_meal_plan_items", {"title": "x", "days": [{"day": "Mon"}]})
        self.assertEqual(response.status_code, 400)
        mock_llm.__or__.return_value.invoke.assert_not_called()

    def test_requires_login(self, mock_llm):
        self.client.logout()
        self.assertEqual(self._post("shopping_meal_plan_items", PLAN).status_code, 302)


class AisleClassifierTests(TestCase):
    def test_keyword_cases(self):
        from .aisles import classify
        cases = {
            "3 onions": "produce", "500 g chicken thighs": "meat", "400 ml coconut milk": "pantry",
            "1 L chicken stock": "pantry", "2 bell peppers": "produce", "1 tsp black pepper": "spices",
            "Frozen spinach": "frozen", "2 cans chickpeas": "pantry", "6 eggs": "dairy", "eggplant": "produce",
            "200 g egg noodles": "pantry", "Sourdough bread": "bakery", "2 tbsp lime juice": "produce",
            "1 bottle red wine": "drinks", "Kitchen roll": "household", "Cherries": "produce",
            "1 tsp ground coriander": "spices", "Can of tuna": "pantry", "Tuna steak": "meat",
        }
        for text, aisle in cases.items():
            self.assertEqual(classify(text), aisle, text)

    def test_unknown_left_for_ai(self):
        from .aisles import classify
        self.assertEqual(classify("Cebolla"), "")


class AisleViewTests(ShoppingTestCase):
    def test_items_get_aisles_on_add(self):
        data = self._post("shopping_create_list", {"name": "Shop", "items": ["3 onions", "Cebolla"]}).json()
        self.assertEqual([(i["text"], i["aisle"]) for i in data["list"]["items"]], [("3 onions", "produce"), ("Cebolla", "")])

    def test_get_includes_aisle_options_in_store_order(self):
        aisles = self.client.get(reverse("shopping_lists")).json()["aisles"]
        self.assertEqual(aisles[0]["key"], "produce")
        self.assertEqual(aisles[-1]["key"], "other")

    def test_toggle_group_by_aisle(self):
        sl = self._make_list()
        data = self._post("shopping_update_list", {"group_by_aisle": True}, list_id=sl.id).json()
        self.assertTrue(data["list"]["group_by_aisle"])
        sl.refresh_from_db()
        self.assertEqual(sl.name, "Groceries")

    def test_move_item_to_aisle(self):
        sl = self._make_list(items=["Milk"])
        item = sl.items.get()
        data = self._post("shopping_update_item", {"aisle": "drinks"}, item_id=item.id).json()
        self.assertEqual(data["list"]["items"][0]["aisle"], "drinks")
        self.assertEqual(self._post("shopping_update_item", {"aisle": "garage"}, item_id=item.id).status_code, 400)

    def test_editing_text_reclassifies(self):
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["Milk"]}, list_id=sl.id)
        item = sl.items.get()
        data = self._post("shopping_update_item", {"text": "Frozen peas"}, item_id=item.id).json()
        self.assertEqual(data["list"]["items"][0]["aisle"], "frozen")

    @patch("ai_recipe_app.chat.llm")
    def test_sort_aisles_sends_only_unplaced_items(self, mock_llm):
        invoke = mock_llm.__or__.return_value.invoke
        invoke.return_value = '{"aisles": ["produce", "nonsense"]}'
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["3 onions", "Cebolla", "Tamarindo"]}, list_id=sl.id)
        data = self._post("shopping_sort_aisles", list_id=sl.id).json()
        prompt = invoke.call_args.args[0][0].content
        self.assertIn("0. Cebolla", prompt)
        self.assertIn("1. Tamarindo", prompt)
        self.assertNotIn("onions", prompt)
        self.assertEqual(data["sorted"], 2)
        aisles = {i["text"]: i["aisle"] for i in data["list"]["items"]}
        self.assertEqual(aisles, {"3 onions": "produce", "Cebolla": "produce", "Tamarindo": "other"})

    @patch("ai_recipe_app.chat.llm")
    def test_sort_aisles_noop_when_all_placed(self, mock_llm):
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["3 onions"]}, list_id=sl.id)
        self.assertEqual(self._post("shopping_sort_aisles", list_id=sl.id).json()["sorted"], 0)
        mock_llm.__or__.return_value.invoke.assert_not_called()

    @patch("ai_recipe_app.chat.llm")
    def test_sort_aisles_failure(self, mock_llm):
        mock_llm.__or__.return_value.invoke.side_effect = RuntimeError("boom")
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["Cebolla"]}, list_id=sl.id)
        self.assertEqual(self._post("shopping_sort_aisles", list_id=sl.id).status_code, 502)
        self.assertEqual(sl.items.get().aisle, "")


class PantryNameTests(TestCase):
    def test_strips_quantities(self):
        from .pantry import pantry_name
        cases = {
            "500 g chicken thighs": "chicken thighs", "2 cans of chickpeas": "chickpeas", "Salt": "Salt",
            "1 1/2 cups rice": "rice", "3 large eggs": "eggs", "1 bunch coriander": "coriander",
            "½ tsp cumin": "cumin", "2 x 400g tins tomatoes": "tomatoes", "Free-range eggs (12)": "Free-range eggs",
            "Jar of honey": "honey", "Can opener": "Can opener",
        }
        for text, name in cases.items():
            self.assertEqual(pantry_name(text), name, text)


class PantryTests(ShoppingTestCase):
    def _pantry(self):
        return [i["name"] for i in self.client.get(reverse("pantry")).json()["items"]]

    def test_add_dedupes_and_sorts_into_aisles(self):
        data = self._post("pantry_add", {"items": ["500 g Rice", "rice", "Eggs", "Kitchen roll"]}).json()
        self.assertEqual(data["added"], ["Rice", "Eggs"])      # duplicate and household skipped
        aisles = {i["name"]: i["aisle"] for i in data["items"]}
        self.assertEqual(aisles, {"Eggs": "dairy", "Rice": "pantry"})

    def test_delete_and_clear(self):
        items = self._post("pantry_add", {"items": ["Rice", "Eggs"]}).json()["items"]
        self._post("pantry_delete", item_id=items[0]["id"])
        self.assertEqual(len(self._pantry()), 1)
        self._post("pantry_clear")
        self.assertEqual(self._pantry(), [])

    def test_private(self):
        other = User.objects.create_user(email="o@example.com")
        from .models import PantryItem
        theirs = PantryItem.objects.create(user=other, name="Saffron")
        self.assertEqual(self._pantry(), [])
        self.assertEqual(self._post("pantry_delete", item_id=theirs.id).status_code, 404)

    def test_ticking_adds_and_unticking_removes(self):
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["500 g chicken thighs"]}, list_id=sl.id)
        item = sl.items.get()
        data = self._post("shopping_update_item", {"checked": True}, item_id=item.id).json()
        self.assertEqual(data["pantry"], ["chicken thighs"])
        self.assertEqual(self._pantry(), ["chicken thighs"])
        data = self._post("shopping_update_item", {"checked": False}, item_id=item.id).json()
        self.assertEqual(data["pantry"], "removed")
        self.assertEqual(self._pantry(), [])

    def test_unticking_keeps_items_added_by_hand(self):
        self._post("pantry_add", {"items": ["Eggs"]})
        sl = self._make_list()
        self._post("shopping_add_items", {"items": ["6 eggs"]}, list_id=sl.id)
        item = sl.items.get()
        self._post("shopping_update_item", {"checked": True}, item_id=item.id)   # already there → not re-added
        self._post("shopping_update_item", {"checked": False}, item_id=item.id)
        self.assertEqual(self._pantry(), ["Eggs"])

    def test_list_can_opt_out(self):
        sl = self._make_list()
        self._post("shopping_update_list", {"add_to_pantry": False}, list_id=sl.id)
        self._post("shopping_add_items", {"items": ["Milk"]}, list_id=sl.id)
        data = self._post("shopping_update_item", {"checked": True}, item_id=sl.items.get().id).json()
        self.assertIsNone(data["pantry"])
        self.assertEqual(self._pantry(), [])

    def test_export_includes_pantry(self):
        self._post("pantry_add", {"items": ["Rice"]})
        data = json.loads(self.client.get(reverse("export_data")).content)
        self.assertEqual(data["pantry"], ["Rice"])


# ── Use-by dates ──────────────────────────────────────────────────────────────

from datetime import date, timedelta  # noqa: E402
from io import StringIO  # noqa: E402

from django.core import mail  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.utils import timezone  # noqa: E402

from authentication.models import Notification  # noqa: E402
from .models import PantryItem  # noqa: E402


class ExpiryEstimateTests(TestCase):
    def test_estimates(self):
        from .expiry import estimated_days
        cases = {
            ("chicken thighs", "meat"): 2, ("salmon fillet", "meat"): 1, ("minced beef", "meat"): 1,
            ("ground beef", "meat"): 1, ("Milk", "dairy"): 6, ("eggs", "dairy"): 21, ("cream cheese", "dairy"): 10,
            ("spinach", "produce"): 4, ("strawberries", "produce"): 3, ("red pepper", "produce"): 7,
            ("sourdough loaf", "bakery"): 4, ("dragon fruit", "produce"): 5,          # aisle fallback
            ("rice", "pantry"): None, ("black pepper", "spices"): None, ("frozen peas", "frozen"): None,
            ("tinned tomatoes", "pantry"): None, ("ice cream", "frozen"): None, ("peanut butter", "pantry"): None,
            ("coconut milk", "pantry"): None, ("ground cumin", "spices"): None,
        }
        for (name, aisle), days in cases.items():
            self.assertEqual(estimated_days(name, aisle), days, name)

    def test_when_text(self):
        from .expiry import when_text
        today = date(2026, 12, 17)
        self.assertEqual([when_text(today + timedelta(days=n), today) for n in (-1, 0, 1, 4)],
                         ["expired", "today", "tomorrow", "in 4 days"])


class PantryExpiryTests(ShoppingTestCase):
    def test_perishables_get_an_estimate(self):
        items = {i["name"]: i for i in self._post("pantry_add", {"items": ["Chicken thighs", "Rice"]}).json()["items"]}
        today = timezone.localdate()
        self.assertEqual(items["Chicken thighs"]["expires_on"], (today + timedelta(days=2)).isoformat())
        self.assertTrue(items["Chicken thighs"]["expiry_estimated"])
        self.assertIsNone(items["Rice"]["expires_on"])

    def test_set_and_clear_date(self):
        item = self._post("pantry_add", {"items": ["Milk"]}).json()["items"][0]
        PantryItem.objects.filter(id=item["id"]).update(expiry_notified_on=timezone.localdate())
        data = self._post("pantry_expiry", {"expires_on": "2026-12-30"}, item_id=item["id"]).json()
        self.assertEqual(data["items"][0]["expires_on"], "2026-12-30")
        self.assertFalse(data["items"][0]["expiry_estimated"])
        self.assertIsNone(PantryItem.objects.get(id=item["id"]).expiry_notified_on)   # a new date can be reminded again
        data = self._post("pantry_expiry", {"expires_on": None}, item_id=item["id"]).json()
        self.assertIsNone(data["items"][0]["expires_on"])

    def test_bad_dates_rejected(self):
        item = self._post("pantry_add", {"items": ["Milk"]}).json()["items"][0]
        self.assertEqual(self._post("pantry_expiry", {"expires_on": "next week"}, item_id=item["id"]).status_code, 400)
        self.assertEqual(self._post("pantry_expiry", {"expires_on": "2099-01-01"}, item_id=item["id"]).status_code, 400)

    def test_other_users_items_are_off_limits(self):
        other = User.objects.create_user(email="other@example.com")
        item = PantryItem.objects.create(user=other, name="Milk")
        self.assertEqual(self._post("pantry_expiry", {"expires_on": "2026-12-30"}, item_id=item.id).status_code, 404)


class ExpiryReminderTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="fridge@example.com")
        self.today = timezone.localdate()

    def item(self, name, days, **extra):
        return PantryItem.objects.create(user=self.user, name=name, expires_on=self.today + timedelta(days=days), **extra)

    def run_command(self):
        call_command("send_notifications", "--kind", "expiring", stdout=StringIO())

    def test_reminds_once_about_items_going_off(self):
        self.item("Spinach", 0)
        self.item("Chicken thighs", 1, expiry_estimated=True)
        self.item("Rice", 30)
        self.item("Old yogurt", -5)                 # long gone: not nagged about
        self.run_command()
        note = Notification.objects.get(user=self.user, type="expiring")
        self.assertEqual(note.title, "Use up soon: Spinach, Chicken thighs")
        self.assertIn("Spinach (today)", note.body)
        self.assertEqual(note.link, "/chat/?pantry=expiring")
        self.assertEqual(len(mail.outbox), 1)
        self.run_command()                          # next run: already reminded
        self.assertEqual(Notification.objects.filter(user=self.user, type="expiring").count(), 1)

    def test_respects_the_switch(self):
        self.user.notif_expiry_reminders = False
        self.user.save()
        self.item("Spinach", 0)
        self.run_command()
        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_switch_saved_from_settings(self):
        self.client.force_login(self.user)
        self.client.post(reverse("save_notification_prefs"), data=json.dumps({"expiry_reminders": False}),
                         content_type="application/json")
        self.user.refresh_from_db()
        self.assertFalse(self.user.notif_expiry_reminders)


# ── Quantities ────────────────────────────────────────────────────────────────

class PantryQuantityParsingTests(TestCase):
    def test_split_quantity(self):
        from .pantry import split_quantity
        cases = {
            "500 g chicken thighs": ("500 g", "chicken thighs"), "2 cans of chickpeas": ("2 cans", "chickpeas"),
            "Free-range eggs (12)": ("12", "Free-range eggs"), "2 x 400g tins tomatoes": ("2 x 400g tins", "tomatoes"),
            "½ tsp cumin": ("½ tsp", "cumin"), "6 eggs": ("6", "eggs"), "Salt": ("", "Salt"), "Can opener": ("", "Can opener"),
        }
        for text, expected in cases.items():
            self.assertEqual(split_quantity(text), expected, text)

    def test_add_quantities(self):
        from .pantry import add_quantities
        self.assertEqual(add_quantities("6", "6"), "12")
        self.assertEqual(add_quantities("500 g", "250g"), "750 g")
        self.assertEqual(add_quantities("1 can", "2 cans"), "3 cans")
        self.assertEqual(add_quantities("1.5 kg", "0.5 kg"), "2 kg")
        self.assertIsNone(add_quantities("500 g", "1 kg"))
        self.assertIsNone(add_quantities("½ cup", "1 cup"))


class PantryQuantityTests(ShoppingTestCase):
    def items(self):
        return {i["name"]: i["quantity"] for i in self.client.get(reverse("pantry")).json()["items"]}

    def test_add_keeps_quantity(self):
        self._post("pantry_add", {"items": ["500 g chicken thighs", "Salt"]})
        self.assertEqual(self.items(), {"chicken thighs": "500 g", "Salt": ""})

    def test_adding_again_adds_up(self):
        self._post("pantry_add", {"items": ["6 eggs", "500 g rice"]})
        data = self._post("pantry_add", {"items": ["6 Eggs", "1 kg rice", "olive oil"]}).json()
        self.assertEqual(data["updated"], ["eggs", "rice"])
        self.assertEqual(data["added"], ["olive oil"])
        self.assertEqual(self.items(), {"eggs": "12", "rice": "500 g + 1 kg", "olive oil": ""})

    def test_quantity_given_later_fills_in(self):
        self._post("pantry_add", {"items": ["eggs"]})
        self._post("pantry_add", {"items": ["6 eggs"]})
        self.assertEqual(self.items(), {"eggs": "6"})

    def test_update_quantity(self):
        item = self._post("pantry_add", {"items": ["eggs"]}).json()["items"][0]
        self._post("pantry_update", {"quantity": "  10  "}, item_id=item["id"])
        self.assertEqual(self.items(), {"eggs": "10"})
        self._post("pantry_update", {"quantity": ""}, item_id=item["id"])
        self.assertEqual(self.items(), {"eggs": ""})
        other = User.objects.create_user(email="x@example.com")
        theirs = PantryItem.objects.create(user=other, name="Milk")
        self.assertEqual(self._post("pantry_update", {"quantity": "1"}, item_id=theirs.id).status_code, 404)

    def test_ticked_shopping_item_brings_its_quantity(self):
        sl = self._make_list(items=["2 cans of chickpeas"])
        self._post("shopping_update_item", {"checked": True}, item_id=sl.items.get().id)
        self.assertEqual(self.items(), {"chickpeas": "2 cans"})


# ── Cooking uses up pantry items ──────────────────────────────────────────────

class PantryUsageMathTests(TestCase):
    def test_matching(self):
        from .usage import match_score, tokens
        same = [("eggs", "eggs"), ("boneless chicken thighs", "chicken thighs"), ("chicken", "chicken thighs"),
                ("extra virgin olive oil", "olive oil"), ("lemon juice", "lemons"), ("fresh coriander", "coriander"),
                ("red onion", "onions"), ("egg yolks", "eggs")]
        different = [("coconut milk", "milk"), ("peanut butter", "butter"), ("chicken stock", "chicken thighs"),
                     ("garlic", "garlic powder"), ("sweet potato", "potatoes"), ("cream cheese", "cheese"),
                     ("brown sugar", "sugar"), ("salt", "black pepper")]
        for ing, pantry in same:
            self.assertGreater(match_score(tokens(ing), tokens(pantry)), 0, f"{ing} ↔ {pantry}")
        for ing, pantry in different:
            self.assertEqual(match_score(tokens(ing), tokens(pantry)), 0, f"{ing} ↔ {pantry}")

    def test_parse_amount(self):
        from .usage import parse_amount
        self.assertEqual(parse_amount("1 1/2 cups"), (1.5, "cup"))
        self.assertEqual(parse_amount("1 ½ cups"), (1.5, "cup"))
        self.assertEqual(parse_amount("400 g"), (400, "g"))
        self.assertEqual(parse_amount("2-3"), (3, ""))
        self.assertEqual(parse_amount("2 tbsps"), (2, "tbsp"))
        self.assertIsNone(parse_amount("to taste"))

    def test_remaining(self):
        from .usage import remaining
        cases = [("6", ["4 large"], ("2", False)), ("1 litre", ["200 ml"], ("800 ml", False)),
                 ("2 kg", ["500 g"], ("1.5 kg", False)), ("200 g", ["4 oz"], ("87 g", False)),
                 ("2 cans", ["1 can"], ("1 can", False)), ("500 g", ["600 g"], ("", True)),
                 ("6", ["2", "4"], ("", True)), ("2 kg", ["1 cup"], (None, False)),
                 ("1 bunch", ["1 handful"], (None, False)), ("6", ["to taste"], (None, False))]
        for current, used, expected in cases:
            self.assertEqual(remaining(current, used), expected, f"{current} - {used}")


class PantryUseViewTests(ShoppingTestCase):
    def setUp(self):
        super().setUp()
        for name, qty in [("eggs", "6"), ("milk", "1 litre"), ("chicken thighs", "500 g"), ("olive oil", "")]:
            PantryItem.objects.create(user=self.user, name=name, quantity=qty)

    def test_preview_changes_nothing(self):
        data = self._post("pantry_use_preview", {"ingredients": [
            {"qty": "4 large", "name": "eggs"}, {"qty": "200 ml", "name": "whole milk"},
            {"qty": "600 g", "name": "chicken thighs"}, {"qty": "2 tbsp", "name": "olive oil"},
            {"qty": "1 tsp", "name": "salt"}]}).json()
        by_name = {m["name"]: m for m in data["matches"]}
        self.assertEqual((by_name["eggs"]["remaining"], by_name["eggs"]["action"]), ("2", "set"))
        self.assertEqual(by_name["milk"]["remaining"], "800 ml")
        self.assertEqual(by_name["chicken thighs"]["action"], "remove")
        self.assertFalse(by_name["olive oil"]["confident"])
        self.assertEqual(data["unmatched"], 1)
        self.assertEqual(PantryItem.objects.get(name="eggs").quantity, "6")

    def test_apply(self):
        ids = dict(PantryItem.objects.values_list("name", "id"))
        data = self._post("pantry_use", {"changes": [
            {"id": ids["eggs"], "action": "set", "quantity": "2"},
            {"id": ids["chicken thighs"], "action": "remove"},
            {"id": 999999, "action": "remove"}]}).json()
        self.assertEqual((data["updated"], data["removed"]), (1, 1))
        self.assertEqual(dict(PantryItem.objects.values_list("name", "quantity")),
                         {"eggs": "2", "milk": "1 litre", "olive oil": ""})

    def test_cannot_touch_other_users_items(self):
        other = User.objects.create_user(email="other2@example.com")
        theirs = PantryItem.objects.create(user=other, name="caviar", quantity="1 tin")
        self._post("pantry_use", {"changes": [{"id": theirs.id, "action": "remove"}]})
        self.assertTrue(PantryItem.objects.filter(id=theirs.id).exists())

    def test_empty_recipe_rejected(self):
        self.assertEqual(self._post("pantry_use_preview", {"ingredients": []}).status_code, 400)
