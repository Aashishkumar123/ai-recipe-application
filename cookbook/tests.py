import json

from django.test import Client, TestCase
from django.urls import reverse

from ai_recipe_app.models import Chat
from authentication.models import User
from .models import SavedRecipe, parse_minutes

RECIPE = {
    "title": "Spaghetti Carbonara",
    "html": "<h1>🍽️ Spaghetti Carbonara</h1><p>Silky.</p>",
    "kind": "recipe",
    "country": "Italy 🇮🇹",
    "prep": "10 min",
    "cook": "15 min",
    "servings": "2",
    "difficulty": "medium",
    "ingredients": ["spaghetti", "eggs", "pecorino"],
}


class CookbookTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="cook@example.com")
        self.client.force_login(self.user)
        self.chat = Chat.objects.create(user=self.user, title="Carbonara")

    def _post(self, name, body=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), data=json.dumps(body or {}), content_type="application/json")

    def _save(self, **overrides):
        return self._post("cookbook_save", {**RECIPE, "chat_id": str(self.chat.id), **overrides})


class ParseMinutesTests(TestCase):
    def test_parse(self):
        self.assertEqual(parse_minutes("45 min"), 45)
        self.assertEqual(parse_minutes("1 hr 20 min"), 80)
        self.assertEqual(parse_minutes("2 hours"), 120)
        self.assertIsNone(parse_minutes("overnight"))


class SaveRecipeTests(CookbookTestCase):
    def test_save_derives_fields(self):
        data = self._save().json()
        self.assertTrue(data["created"])
        recipe = SavedRecipe.objects.get()
        self.assertEqual(recipe.total_minutes, 25)
        self.assertEqual(recipe.difficulty, "Medium")
        self.assertEqual(recipe.cuisine, "Italy")
        self.assertEqual(recipe.flag, "🇮🇹")
        self.assertTrue(recipe.is_quick)
        self.assertEqual(recipe.ingredients, "spaghetti\neggs\npecorino")
        self.assertEqual(recipe.source_chat, self.chat)

    def test_saving_twice_returns_existing(self):
        first = self._save().json()["recipe"]["id"]
        second = self._save(title="spaghetti carbonara").json()
        self.assertFalse(second["created"])
        self.assertEqual(second["recipe"]["id"], first)
        self.assertEqual(SavedRecipe.objects.count(), 1)

    def test_other_users_chat_not_linked(self):
        other_chat = Chat.objects.create(user=User.objects.create_user(email="o@example.com"), title="x")
        self._save(chat_id=str(other_chat.id))
        self.assertIsNone(SavedRecipe.objects.get().source_chat)

    def test_survives_chat_deletion(self):
        self._save()
        self.chat.delete()
        recipe = SavedRecipe.objects.get()
        self.assertIsNone(recipe.source_chat)
        self.assertEqual(self.client.get(reverse("cookbook_recipe", args=[recipe.id])).status_code, 200)

    def test_validation(self):
        self.assertEqual(self._save(title="").status_code, 400)
        self.assertEqual(self._save(html=" ").status_code, 400)
        self.assertEqual(self._save(html="x" * 200_001).status_code, 400)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self._save().status_code, 302)


class ManageRecipeTests(CookbookTestCase):
    def setUp(self):
        super().setUp()
        self.recipe_id = self._save().json()["recipe"]["id"]

    def test_tags_are_cleaned(self):
        tags = ["Weeknight", "#party", "weeknight", "  ", "x" * 40] + [f"t{i}" for i in range(20)]
        data = self._post("cookbook_tags", {"tags": tags}, recipe_id=self.recipe_id).json()
        self.assertEqual(data["recipe"]["tags"][:3], ["Weeknight", "party", "x" * 24])
        self.assertEqual(len(data["recipe"]["tags"]), 10)

    def test_delete(self):
        self._post("cookbook_delete", recipe_id=self.recipe_id)
        self.assertFalse(SavedRecipe.objects.exists())

    def test_private_to_owner(self):
        other = Client()
        other.force_login(User.objects.create_user(email="o@example.com"))
        self.assertEqual(other.get(reverse("cookbook_recipe", args=[self.recipe_id])).status_code, 404)
        resp = other.post(reverse("cookbook_delete", args=[self.recipe_id]), data="{}", content_type="application/json")
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(other.get(reverse("cookbook")), "Spaghetti Carbonara")

    def test_cookbook_page_lists_recipes_and_filters(self):
        self._post("cookbook_tags", {"tags": ["Weeknight"]}, recipe_id=self.recipe_id)
        response = self.client.get(reverse("cookbook"))
        self.assertContains(response, "Spaghetti Carbonara")
        self.assertContains(response, 'data-filter="cuisine:italy"')
        self.assertContains(response, 'data-filter="tag:weeknight"')
        self.assertContains(response, 'data-quick="1"')

    def test_recipe_page_renders_snapshot(self):
        response = self.client.get(reverse("cookbook_recipe", args=[self.recipe_id]))
        self.assertContains(response, "<h1>🍽️ Spaghetti Carbonara</h1>", html=False)
        self.assertContains(response, "window.COOKBOOK_PAGE")

    def test_chat_page_knows_saved_titles(self):
        response = self.client.get(reverse("chat-history", args=[self.chat.id]))
        self.assertEqual(response.context["saved_recipes"], {"spaghetti carbonara": self.recipe_id})

    def test_export_includes_saved_recipes(self):
        data = json.loads(self.client.get(reverse("export_data")).content)
        self.assertEqual(data["saved_recipes"][0]["title"], "Spaghetti Carbonara")
        self.assertEqual(data["saved_recipes"][0]["ingredients"], ["spaghetti", "eggs", "pecorino"])


class RecipeImageTests(CookbookTestCase):
    def _cache_photo(self, title="Spaghetti Carbonara"):
        from ai_recipe_app.models import FoodImageCache
        FoodImageCache.objects.create(
            key=FoodImageCache.make_key(title), query=title,
            images_json=json.dumps([{"url": "https://images.unsplash.com/photo-1?w=400", "alt": "pasta",
                                     "credit": {"name": "Jane Doe", "link": "https://unsplash.com/@jane?utm_source=recipe_chef"}}]),
        )

    def test_save_attaches_cached_photo(self):
        self._cache_photo()
        data = self._save().json()
        self.assertEqual(data["recipe"]["image_url"], "https://images.unsplash.com/photo-1?w=400")
        recipe = SavedRecipe.objects.get()
        self.assertEqual(recipe.image_credit_name, "Jane Doe")

    def test_no_cached_photo_keeps_flag_card(self):
        self._save()
        response = self.client.get(reverse("cookbook"))
        self.assertEqual(SavedRecipe.objects.get().image_url, "")
        self.assertNotContains(response, 'class="cb-card-img"')

    def test_cookbook_page_backfills_photo_saved_earlier(self):
        self._save()
        self._cache_photo()          # chat fetched the image after the recipe was saved
        response = self.client.get(reverse("cookbook"))
        self.assertContains(response, 'class="cb-card-img"')
        self.assertContains(response, "📷 Jane Doe")
        self.assertEqual(SavedRecipe.objects.get().image_url, "https://images.unsplash.com/photo-1?w=400")

    def test_bad_cache_entry_is_ignored(self):
        from ai_recipe_app.models import FoodImageCache
        FoodImageCache.objects.create(key=FoodImageCache.make_key("Spaghetti Carbonara"), query="x", images_json="[]")
        self._save()
        self.assertEqual(SavedRecipe.objects.get().image_url, "")


    def test_finds_photo_cached_under_legacy_emoji_key(self):
        """Older chat pages cached photos under the title with U+FE0F (from 🍽️) in front."""
        from ai_recipe_app.models import FoodImageCache
        legacy = "\ufe0f Spaghetti Carbonara"
        FoodImageCache.objects.create(
            key=FoodImageCache.make_key(legacy), query=legacy,
            images_json=json.dumps([{"url": "https://images.unsplash.com/legacy", "credit": {"name": "Old Cache"}}]),
        )
        self.assertEqual(self._save().json()["recipe"]["image_url"], "https://images.unsplash.com/legacy")


def nutrition_html(kcal):
    return (f'<h1>Soup</h1><div class="nutrition-panel"><div class="nutrition-grid">'
            f'<div class="nutrition-card nutrition-card--cal"><span class="nutrition-icon">🔥</span>'
            f'<span class="nutrition-value" data-nutrient="Calories" data-per-serving="{kcal}">{kcal}</span>'
            f'<span class="nutrition-label">Calories</span></div></div></div>')


class CaloriesTests(CookbookTestCase):
    def make(self, html, title="Soup"):
        return SavedRecipe.objects.create(user=self.user, title=title, html=html)

    def test_reads_calories_from_card(self):
        self.assertEqual(self.make(nutrition_html("~420")).calories, 420)
        self.assertEqual(self.make(nutrition_html("~350–400")).calories, 375)
        self.assertEqual(self.make(nutrition_html("~1,200")).calories, 1200)

    def test_older_cards_and_missing_nutrition(self):
        old = '<div class="nutrition-grid"><div class="nutrition-card nutrition-card--cal"><span class="nutrition-icon">🔥</span><span class="nutrition-value">~610</span></div></div>'
        self.assertEqual(self.make(old).calories, 610)
        self.assertIsNone(self.make("<h1>No nutrition</h1>").calories)
        self.assertIsNone(self.make(nutrition_html("—")).calories)

    def test_light_filter_and_card_label(self):
        self.make(nutrition_html("~380"), title="Light soup")
        self.make(nutrition_html("~900"), title="Lasagne")
        page = self.client.get(reverse("cookbook")).content.decode()
        self.assertIn("🔥 380 kcal", page)
        self.assertIn('data-filter="light"', page)
        self.assertEqual(page.count('data-light="1"'), 1)
