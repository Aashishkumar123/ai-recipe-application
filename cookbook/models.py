import json
import re

from django.conf import settings
from django.db import models


class SavedRecipe(models.Model):
    """A snapshot of a recipe card saved to the user's cookbook (survives chat deletion)."""

    KIND_CHOICES = [("recipe", "Recipe"), ("pantry", "Pantry")]

    user        = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_recipes")
    source_chat = models.ForeignKey("ai_recipe_app.Chat", on_delete=models.SET_NULL, null=True, blank=True, related_name="saved_recipes")
    title       = models.CharField(max_length=200)
    html        = models.TextField()   # rendered recipe card, as saved from the chat
    kind        = models.CharField(max_length=10, choices=KIND_CHOICES, default="recipe")
    country     = models.CharField(max_length=80, blank=True)   # e.g. "Italy 🇮🇹"
    difficulty  = models.CharField(max_length=10, blank=True)
    prep        = models.CharField(max_length=40, blank=True)
    cook        = models.CharField(max_length=40, blank=True)
    total_minutes = models.PositiveIntegerField(null=True, blank=True)
    servings    = models.CharField(max_length=20, blank=True)
    ingredients = models.TextField(blank=True)   # newline-separated names, for search
    tags        = models.JSONField(default=list, blank=True)
    # Unsplash photo reused from the chat's image cache (credit is required by Unsplash)
    image_url         = models.URLField(max_length=500, blank=True)
    image_credit_name = models.CharField(max_length=100, blank=True)
    image_credit_link = models.URLField(max_length=500, blank=True)
    # Public link (/r/<share_token>/); the code is kept when sharing is turned off so the link comes back
    is_public   = models.BooleanField(default=False)
    share_token = models.CharField(max_length=24, unique=True, null=True, blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return f"{self.title} ({self.user.email})"

    @property
    def region(self) -> str:
        """ISO country code from the flag ("Italy 🇮🇹" → "IT"), so the page can name it in any language."""
        letters = [chr(ord(c) - 0x1F1E6 + 65) for c in self.country if 0x1F1E6 <= ord(c) <= 0x1F1FF]
        return "".join(letters[:2]) if len(letters) >= 2 else ""

    @property
    def cuisine(self) -> str:
        """Country without its flag emoji: "Italy 🇮🇹" → "Italy"."""
        return re.sub(r"[\U0001F1E6-\U0001F1FF️]", "", self.country).strip()

    def attach_cached_image(self, save=True) -> bool:
        """Use the first Unsplash photo the chat already fetched for this title. No API call."""
        from ai_recipe_app.models import FoodImageCache

        cached = FoodImageCache.lookup(self.title)
        try:
            photo = json.loads(cached.images_json)[0] if cached else None
        except (ValueError, IndexError):
            photo = None
        if not photo or not photo.get("url"):
            return False
        self.image_url = photo["url"][:500]
        self.image_credit_name = (photo.get("credit") or {}).get("name", "")[:100]
        self.image_credit_link = (photo.get("credit") or {}).get("link", "")[:500]
        if save:
            self.save(update_fields=["image_url", "image_credit_name", "image_credit_link"])
        return True

    @property
    def flag(self) -> str:
        """The flag emoji from country, if any: "Italy 🇮🇹" → "🇮🇹"."""
        match = re.search(r"[\U0001F1E6-\U0001F1FF]{2}", self.country)
        return match.group(0) if match else ""

    @property
    def is_quick(self) -> bool:
        return self.total_minutes is not None and self.total_minutes <= 30

    @property
    def calories(self) -> int | None:
        """Per-serving kcal read from the saved nutrition card ("~350–400" → 375)."""
        match = re.search(r'nutrition-card--cal.*?class="nutrition-value"[^>]*>([^<]*)<', self.html, re.S)
        nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", match.group(1))[:2]] if match else []
        return round(sum(nums) / len(nums)) if nums else None

    @property
    def is_light(self) -> bool:
        return self.calories is not None and self.calories <= LIGHT_KCAL

    def to_dict(self):
        return {
            "id":            self.id,
            "title":         self.title,
            "kind":          self.kind,
            "country":       self.country,
            "cuisine":       self.cuisine,
            "region":        self.region,
            "difficulty":    self.difficulty,
            "prep":          self.prep,
            "cook":          self.cook,
            "total_minutes": self.total_minutes,
            "servings":      self.servings,
            "calories":      self.calories,
            "tags":          self.tags,
            "image_url":     self.image_url,
            "source_chat":   str(self.source_chat_id) if self.source_chat_id else None,
            "created_at":    self.created_at.isoformat(),
        }


LIGHT_KCAL = 500   # "Light" filter in My Recipes, per serving


class Collection(models.Model):
    """A named folder of saved recipes ("Weeknight dinners"), shareable at /c/<share_token>/."""

    user        = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recipe_collections")
    name        = models.CharField(max_length=60)
    description = models.CharField(max_length=200, blank=True)
    recipes     = models.ManyToManyField(SavedRecipe, through="CollectionRecipe", related_name="collections")
    is_public   = models.BooleanField(default=False)
    share_token = models.CharField(max_length=24, unique=True, null=True, blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.user.email})"

    def ordered_recipes(self):
        """Recipes in the order they were added."""
        return self.recipes.order_by("collectionrecipe__added_at", "collectionrecipe__id")

    def to_dict(self, request=None):
        from django.urls import reverse
        url = ""
        if self.share_token:
            path = reverse("public_collection", args=[self.share_token])
            url = request.build_absolute_uri(path) if request else path
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "recipe_ids": list(self.ordered_recipes().values_list("id", flat=True)),
            "is_public": self.is_public, "url": url,
        }


class CollectionRecipe(models.Model):
    collection = models.ForeignKey(Collection, on_delete=models.CASCADE)
    recipe     = models.ForeignKey(SavedRecipe, on_delete=models.CASCADE)
    added_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["collection", "recipe"], name="unique_recipe_per_collection")]


def parse_minutes(text: str) -> int | None:
    """"1 hr 20 min" → 80, "45 min" → 45, "2 hours" → 120; None if no time found."""
    t = (text or "").lower()
    hours = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", t)
    mins = re.search(r"(\d+)\s*(?:m|min|mins|minute|minutes)\b", t)
    if not hours and not mins:
        return None
    return round(float(hours.group(1)) * 60 if hours else 0) + (int(mins.group(1)) if mins else 0)


def dish_key(title: str) -> str:
    """Grouping key for a dish name: "Chicken Tikka Masala!" and "chicken tikka masala" count as one."""
    return " ".join(re.sub(r"[^\w]+", " ", title.lower()).split())[:200]


class CookEvent(models.Model):
    """Someone cooked a recipe ("✅ Cooked it", or finishing cook mode). Drives "most-cooked dishes"."""

    SOURCE_CHOICES = [("button", "Cooked it button"), ("cook_mode", "Finished cook mode")]

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cook_events")
    title      = models.CharField(max_length=200)
    dish_key   = models.CharField(max_length=200, db_index=True)
    source     = models.CharField(max_length=10, choices=SOURCE_CHOICES, default="button")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.email} cooked {self.title}"
