from django.urls import path

from . import views

urlpatterns = [
    path("",                          views.cookbook,      name="cookbook"),
    path("<int:recipe_id>/",          views.recipe_detail, name="cookbook_recipe"),
    path("api/save/",                 views.save_recipe,   name="cookbook_save"),
    path("api/<int:recipe_id>/delete/", views.delete_recipe, name="cookbook_delete"),
    path("api/<int:recipe_id>/tags/",   views.update_tags,   name="cookbook_tags"),
]
