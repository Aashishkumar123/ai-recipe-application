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


# ── Collections & public sharing ──────────────────────────────────────────────

import tempfile  # noqa: E402
from io import BytesIO  # noqa: E402
from unittest.mock import patch  # noqa: E402

from django.test import override_settings  # noqa: E402
from PIL import Image  # noqa: E402

from .models import Collection  # noqa: E402

CARD = ('<h1>🍽️ Pad Thai</h1><p>Prep: 15 min · Cook: 10 min</p><p>Sweet, sour and smoky rice noodles with prawns.</p>'
        '<div class="nutrition-split-bar"><span class="nutrition-seg" style="width:30%;position:fixed"></span></div>'
        '<button class="cook-now-btn">Cook Now</button><img src=x onerror="alert(1)"><script>alert(2)</script>'
        '<a href="javascript:alert(3)">bad</a><a href="https://en.wikipedia.org/wiki/Pad_thai" data-x="1">Pad thai</a>')


class SanitizerTests(TestCase):
    def test_public_html_is_safe(self):
        from .sharing import safe_recipe_html
        html = safe_recipe_html(CARD)
        for bad in ("<script", "onerror", "javascript:", "<button", "Cook Now", "<img", "position:fixed"):
            self.assertNotIn(bad, html)
        for kept in ('<h1>🍽️ Pad Thai</h1>', 'class="nutrition-seg"', "width:30%", 'data-x="1"',
                     'href="https://en.wikipedia.org/wiki/Pad_thai"', "Sweet, sour"):
            self.assertIn(kept, html)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SharingTests(CookbookTestCase):
    def setUp(self):
        super().setUp()
        self.recipe = SavedRecipe.objects.create(user=self.user, title="Pad Thai", html=CARD, country="Thailand 🇹🇭",
                                                 total_minutes=25, servings="2")
        self.other_recipe = SavedRecipe.objects.create(user=self.user, title="Tiramisu", html="<h1>Tiramisu</h1>")

    def test_recipe_link_on_and_off(self):
        data = self._post("cookbook_share", {"public": True}, recipe_id=self.recipe.id).json()
        self.assertTrue(data["is_public"])
        token = self.recipe.__class__.objects.get(id=self.recipe.id).share_token
        self.assertTrue(data["url"].endswith(f"/r/{token}/"))
        page = Client().get(f"/r/{token}/").content.decode()
        self.assertIn('<meta property="og:title" content="Pad Thai">', page)
        self.assertIn('content="Sweet, sour and smoky rice noodles with prawns."', page)
        self.assertIn(f"/r/{token}/preview.png?v=", page)
        self.assertIn('name="twitter:card" content="summary_large_image"', page)
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("cook@example.com", page)
        # Off: the link stops working, and comes back unchanged when turned on again
        self._post("cookbook_share", {"public": False}, recipe_id=self.recipe.id)
        self.assertEqual(Client().get(f"/r/{token}/").status_code, 404)
        again = self._post("cookbook_share", {"public": True}, recipe_id=self.recipe.id).json()
        self.assertEqual(again["url"], data["url"])

    def test_unknown_link_404(self):
        self.assertEqual(Client().get("/r/nope/").status_code, 404)
        self.assertEqual(Client().get("/c/nope/").status_code, 404)

    def test_preview_image(self):
        self._post("cookbook_share", {"public": True}, recipe_id=self.recipe.id)
        token = SavedRecipe.objects.get(id=self.recipe.id).share_token
        response = Client().get(f"/r/{token}/preview.png")
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (1200, 630))

    def test_photos_only_fetched_from_unsplash(self):
        from .sharing import _fetch_photo
        with patch("cookbook.sharing.httpx.get") as get:
            self.assertIsNone(_fetch_photo("http://169.254.169.254/latest/meta-data"))
            self.assertIsNone(_fetch_photo("https://evil.example/photo.jpg"))
            get.assert_not_called()

    def test_collection_lifecycle(self):
        data = self._post("collection_create", {"name": "  Weeknight   dinners ", "recipe_ids": [self.recipe.id]}).json()
        cid = data["collection"]["id"]
        self.assertEqual(data["collection"]["name"], "Weeknight dinners")
        self.assertEqual(data["collection"]["recipe_ids"], [self.recipe.id])
        data = self._post("collection_update", {"recipe_ids": [self.recipe.id, self.other_recipe.id], "description": "Quick ones"},
                          collection_id=cid).json()
        self.assertEqual(data["collection"]["recipe_ids"], [self.recipe.id, self.other_recipe.id])
        shared = self._post("collection_share", {"public": True}, collection_id=cid).json()["collection"]
        token = Collection.objects.get(id=cid).share_token
        page = Client().get(f"/c/{token}/").content.decode()
        self.assertIn('<meta property="og:title" content="Weeknight dinners">', page)
        self.assertIn("Quick ones", page)
        self.assertIn(f"/c/{token}/{self.recipe.id}/", page)
        self.assertIn(shared["url"], page)
        # Recipes open inside the collection, even though they aren't shared on their own
        self.assertEqual(Client().get(f"/c/{token}/{self.recipe.id}/").status_code, 200)
        self._post("collection_update", {"recipe_ids": [self.recipe.id]}, collection_id=cid)
        self.assertEqual(Client().get(f"/c/{token}/{self.other_recipe.id}/").status_code, 404)
        # Deleting the collection keeps its recipes
        self._post("collection_delete", collection_id=cid)
        self.assertEqual(Client().get(f"/c/{token}/").status_code, 404)
        self.assertTrue(SavedRecipe.objects.filter(id=self.recipe.id).exists())

    def test_recipe_page_sets_collections(self):
        a = Collection.objects.create(user=self.user, name="A")
        b = Collection.objects.create(user=self.user, name="B")
        self._post("cookbook_recipe_collections", {"collection_ids": [a.id, b.id]}, recipe_id=self.recipe.id)
        self._post("cookbook_recipe_collections", {"collection_ids": [b.id]}, recipe_id=self.recipe.id)
        self.assertEqual(list(self.recipe.collections.values_list("name", flat=True)), ["B"])

    def test_cannot_use_other_peoples_things(self):
        other = User.objects.create_user(email="other@example.com")
        theirs = SavedRecipe.objects.create(user=other, title="Secret", html="<h1>Secret</h1>")
        their_coll = Collection.objects.create(user=other, name="Theirs")
        mine = self._post("collection_create", {"name": "Mine", "recipe_ids": [theirs.id, self.recipe.id]}).json()["collection"]
        self.assertEqual(mine["recipe_ids"], [self.recipe.id])
        self.assertEqual(self._post("collection_share", {"public": True}, collection_id=their_coll.id).status_code, 404)
        self.assertEqual(self._post("cookbook_share", {"public": True}, recipe_id=theirs.id).status_code, 404)
        self._post("cookbook_recipe_collections", {"collection_ids": [their_coll.id]}, recipe_id=self.recipe.id)
        self.assertFalse(their_coll.recipes.exists())

    def test_name_required(self):
        self.assertEqual(self._post("collection_create", {"name": "  "}).status_code, 400)


class SharedChatSanitizedTests(TestCase):
    def test_shared_chat_html_is_sanitized(self):
        from ai_recipe_app.models import ChatMessage
        user = User.objects.create_user(email="sharer@example.com")
        chat = Chat.objects.create(user=user, title="Pad Thai", is_public=True)
        ChatMessage.objects.create(chat=chat, sender="bot", content=CARD)
        page = Client().get(reverse("public-chat", args=[chat.id])).content.decode()
        self.assertNotIn("<script>alert(2)", page)
        self.assertNotIn("onerror", page)
        self.assertIn("Sweet, sour and smoky", page)
