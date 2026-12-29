from django.db import models
from uuid import uuid4
import hashlib

class Chat(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    title=models.CharField(max_length=255)
    is_public=models.BooleanField(default=False)
    is_pinned=models.BooleanField(default=False)
    is_archived=models.BooleanField(default=False)   # hidden from the sidebar, listed in Settings → Privacy
    is_locked=models.BooleanField(default=False)     # messages need the chat passcode (ai_recipe_app/chat_lock.py)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    user=models.ForeignKey('authentication.User', on_delete=models.CASCADE, related_name='chats')

    def __str__(self):
        return self.title

class ChatMessage(models.Model):
    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name='messages')
    sender = models.CharField(max_length=10, choices=[('user', 'User'), ('bot', 'Bot')])
    content = models.TextField()
    raw_content = models.TextField(blank=True, default='')
    image = models.ImageField(upload_to='chat_images/', null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.sender} at {self.timestamp}: {self.content[:50]}"


class StepDetail(models.Model):
    """Cached LLM explanation for a single instruction step."""
    key        = models.CharField(max_length=64, unique=True)  # sha256 of recipe|step|language
    step_text  = models.TextField()
    detail     = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def make_key(recipe: str, step: str, language: str = "English") -> str:
        return hashlib.sha256(f"{recipe.lower()}|{step.lower()}|{language.lower()}".encode()).hexdigest()

    def __str__(self):
        return f"StepDetail({self.key[:8]}…)"


class FoodImageCache(models.Model):
    """Cached Unsplash image results keyed by normalised dish query."""
    key        = models.CharField(max_length=64, unique=True)  # sha256 of query
    query      = models.CharField(max_length=255)
    images_json = models.TextField()  # JSON array: [{url, alt, credit:{name,link}}]
    created_at = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def make_key(query: str) -> str:
        return hashlib.sha256(query.strip().lower().encode()).hexdigest()

    @classmethod
    def lookup(cls, query: str):
        """Cached entry for a dish title. Older chat pages sent the title with the 🍽️ emoji's
        invisible variation selector (U+FE0F) still in front, so try that form too."""
        keys = [cls.make_key(query), cls.make_key("\ufe0f " + query.strip())]
        return cls.objects.filter(key__in=keys).first()

    def __str__(self):
        return f"FoodImageCache({self.query!r})"


class DailyMeals(models.Model):
    """One person's "Today's menu" (breakfast, lunch, snack, dinner) for one day; see daily_meals.py."""
    user       = models.ForeignKey('authentication.User', on_delete=models.CASCADE, related_name='daily_meals')
    day        = models.DateField()
    language   = models.CharField(max_length=40, default="English")
    meals      = models.JSONField(default=list)   # [{meal, emoji, title, why, minutes, uses, backup}]
    shuffles   = models.PositiveSmallIntegerField(default=0)
    translations = models.JSONField(default=dict, blank=True)   # language → the same meals translated (switching language)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "day"], name="daily_meals_one_per_day")]
        ordering = ["-day"]

    def __str__(self):
        return f"DailyMeals({self.user_id}, {self.day})"
