from django.contrib import admin

from .models import CookEvent, SavedRecipe


@admin.register(SavedRecipe)
class SavedRecipeAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "country", "difficulty", "created_at")
    search_fields = ("title", "user__email")


@admin.register(CookEvent)
class CookEventAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "source", "created_at")
    list_filter = ("source",)
    search_fields = ("title", "user__email")
