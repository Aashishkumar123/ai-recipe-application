from django.urls import path

from . import views

# Public share links — no sign-in needed
urlpatterns = [
    path("r/<str:token>/",                          views.public_recipe,                    name="public_recipe"),
    path("r/<str:token>/preview.png",               views.public_recipe_preview,            name="public_recipe_preview"),
    path("c/<str:token>/",                          views.public_collection,                name="public_collection"),
    path("c/<str:token>/preview.png",               views.public_collection_preview,        name="public_collection_preview"),
    path("c/<str:token>/<int:recipe_id>/",          views.public_collection_recipe,         name="public_collection_recipe"),
    path("c/<str:token>/<int:recipe_id>/preview.png", views.public_collection_recipe_preview, name="public_collection_recipe_preview"),
]
