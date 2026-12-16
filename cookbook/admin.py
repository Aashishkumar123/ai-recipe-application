from django.contrib import admin

from .models import SavedRecipe


@admin.register(SavedRecipe)
class SavedRecipeAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "country", "difficulty", "created_at")
    search_fields = ("title", "user__email")
