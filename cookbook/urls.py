from django.urls import path

from . import views

urlpatterns = [
    path("",                          views.cookbook,      name="cookbook"),
    path("<int:recipe_id>/",          views.recipe_detail, name="cookbook_recipe"),
    path("api/save/",                 views.save_recipe,   name="cookbook_save"),
    path("api/cooked/",               views.record_cooked, name="cookbook_cooked"),
    path("api/<int:recipe_id>/delete/", views.delete_recipe, name="cookbook_delete"),
    path("api/<int:recipe_id>/tags/",   views.update_tags,   name="cookbook_tags"),
    path("api/<int:recipe_id>/share/",  views.share_recipe,  name="cookbook_share"),
    path("api/<int:recipe_id>/collections/", views.recipe_collections, name="cookbook_recipe_collections"),
    path("api/collections/create/",     views.create_collection, name="collection_create"),
    path("api/collections/<int:collection_id>/update/", views.update_collection, name="collection_update"),
    path("api/collections/<int:collection_id>/delete/", views.delete_collection, name="collection_delete"),
    path("api/collections/<int:collection_id>/share/",  views.share_collection,  name="collection_share"),
]
