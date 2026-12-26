from django.urls import path

from . import views

urlpatterns = [
    path("api/",                              views.lists,         name="shopping_lists"),
    path("api/sync/",                         views.sync,          name="shopping_sync"),
    path("api/create/",                       views.create_list,   name="shopping_create_list"),
    path("api/meal-plan-items/",              views.meal_plan_items, name="shopping_meal_plan_items"),
    path("api/pantry/",                       views.pantry,        name="pantry"),
    path("api/pantry/add/",                   views.pantry_add,    name="pantry_add"),
    path("api/pantry/clear/",                 views.pantry_clear,  name="pantry_clear"),
    path("api/pantry/use-preview/",           views.pantry_use_preview, name="pantry_use_preview"),
    path("api/pantry/use/",                   views.pantry_use,    name="pantry_use"),
    path("api/pantry/<int:item_id>/delete/",  views.pantry_delete, name="pantry_delete"),
    path("api/pantry/<int:item_id>/expiry/",  views.pantry_expiry, name="pantry_expiry"),
    path("api/pantry/<int:item_id>/update/",  views.pantry_update, name="pantry_update"),
    path("api/<int:list_id>/rename/",         views.update_list,   name="shopping_rename_list"),
    path("api/<int:list_id>/update/",         views.update_list,   name="shopping_update_list"),
    path("api/<int:list_id>/sort-aisles/",    views.sort_aisles,   name="shopping_sort_aisles"),
    path("api/<int:list_id>/delete/",         views.delete_list,   name="shopping_delete_list"),
    path("api/<int:list_id>/items/",          views.add_items,     name="shopping_add_items"),
    path("api/<int:list_id>/clear-checked/",  views.clear_checked, name="shopping_clear_checked"),
    path("api/items/<int:item_id>/update/",   views.update_item,   name="shopping_update_item"),
    path("api/items/<int:item_id>/delete/",   views.delete_item,   name="shopping_delete_item"),
]
