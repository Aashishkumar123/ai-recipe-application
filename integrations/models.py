import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone


class UserIntegrations(models.Model):
    """Per-user connection settings for third-party integrations."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="integrations")

    # Calendar feed — secret token in the subscribe URL
    calendar_token = models.CharField(max_length=64, blank=True, db_index=True)

    # Todoist — user's personal API token
    todoist_token = models.CharField(max_length=128, blank=True)
    todoist_account = models.CharField(max_length=255, blank=True)

    # Webhook — POSTed on every new recipe / meal plan
    webhook_url = models.URLField(max_length=500, blank=True)
    webhook_secret = models.CharField(max_length=64, blank=True)
    webhook_last_status = models.CharField(max_length=120, blank=True)
    webhook_last_delivery_at = models.DateTimeField(null=True, blank=True)

    # Personal API token — only the hash is stored
    api_token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    api_token_prefix = models.CharField(max_length=16, blank=True)
    api_token_created_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Integrations({self.user.email})"

    @classmethod
    def for_user(cls, user):
        obj, _ = cls.objects.get_or_create(user=user)
        return obj

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def rotate_calendar_token(self):
        self.calendar_token = secrets.token_urlsafe(32)
        self.save(update_fields=["calendar_token"])

    def rotate_api_token(self) -> str:
        """Create a new API token, store its hash and return the plaintext (shown once)."""
        token = "rc_" + secrets.token_urlsafe(32)
        self.api_token_hash = self.hash_token(token)
        self.api_token_prefix = token[:10]
        self.api_token_created_at = timezone.now()
        self.save(update_fields=["api_token_hash", "api_token_prefix", "api_token_created_at"])
        return token
