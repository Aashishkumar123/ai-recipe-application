from django.contrib import admin

from .models import UserIntegrations


@admin.register(UserIntegrations)
class UserIntegrationsAdmin(admin.ModelAdmin):
    list_display = ("user", "todoist_account", "webhook_url", "api_token_prefix")
    exclude = ("todoist_token", "webhook_secret", "api_token_hash", "calendar_token")
