from django.urls import path

from . import household_views as views

urlpatterns = [
    path("",                        views.household_page, name="household"),
    path("create/",                 views.create,         name="household_create"),
    path("rename/",                 views.rename,         name="household_rename"),
    path("reset-link/",             views.reset_link,     name="household_reset_link"),
    path("leave/",                  views.leave,          name="household_leave"),
    path("delete/",                 views.delete,         name="household_delete"),
    path("decline/",                views.decline,        name="household_decline"),
    path("members/<int:user_id>/remove/", views.remove_member, name="household_remove_member"),
    path("join/<str:code>/",        views.join_page,      name="household_join"),
    path("join/<str:code>/accept/", views.join,           name="household_join_accept"),
]
