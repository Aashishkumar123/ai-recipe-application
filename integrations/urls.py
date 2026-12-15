from django.urls import path

from . import views

urlpatterns = [
    path("api/calendar/",            views.calendar_settings,  name="integrations_calendar"),
    path("api/todoist/connect/",     views.todoist_connect,    name="integrations_todoist_connect"),
    path("api/todoist/disconnect/",  views.todoist_disconnect, name="integrations_todoist_disconnect"),
    path("api/todoist/send/",        views.todoist_send,       name="integrations_todoist_send"),
    path("api/webhook/",             views.webhook_save,       name="integrations_webhook_save"),
    path("api/webhook/delete/",      views.webhook_delete,     name="integrations_webhook_delete"),
    path("api/webhook/test/",        views.webhook_test,       name="integrations_webhook_test"),
    path("api/token/",               views.api_token_settings, name="integrations_api_token"),
    path("calendar/<str:token>.ics", views.calendar_feed,      name="integrations_calendar_feed"),
    path("api/v1/chats/",                 views.api_chats,       name="api_v1_chats"),
    path("api/v1/chats/<uuid:chat_id>/",  views.api_chat_detail, name="api_v1_chat_detail"),
    path("api/v1/recipes/",               views.api_recipes,     name="api_v1_recipes"),
]
