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
