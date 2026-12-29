from django.urls import path
from .import views
from . import chat_lock_views

urlpatterns = [
    path("", views.chat, name="chat"),
    path("<uuid:chat_id>/", views.chat, name="chat-history"),
    path("public/<uuid:chat_id>/", views.public_chat, name="public-chat"),
    path("api/message/", views.chat_message, name="message"),
    path("api/image-recipe/", views.image_recipe, name="image_recipe"),
    path("api/save-bot-message/", views.save_bot_message, name="save_bot_message"),
    path("api/older-messages/", views.older_messages, name="older_messages"),
    path("api/sidebar-chats/", views.sidebar_chats, name="sidebar_chats"),
    path("api/todays-meals/", views.todays_meals, name="todays_meals"),
    path("api/rename-chat/", views.rename_chat, name="rename_chat"),
    path("api/delete-chat/", views.delete_chat, name="delete_chat"),
    path("api/download-pdf/", views.download_pdf, name="download_pdf"),
    path("api/share-chat/", views.share_chat, name="share_chat"),
    path("api/food-images/", views.food_images, name="food_images"),
    path("api/youtube-videos/", views.youtube_videos, name="youtube_videos"),
    path("api/step-detail/", views.step_detail, name="step_detail"),
    path("api/pin-chat/", views.pin_chat, name="pin_chat"),
    path("api/set-model/", views.set_model, name="set_model"),
    path("api/archive-chat/", chat_lock_views.archive_chat, name="archive_chat"),
    path("api/lock-chat/", chat_lock_views.lock_chat, name="lock_chat"),
    path("api/unlock-chats/", chat_lock_views.unlock_chats, name="unlock_chats"),
    path("api/lock-now/", chat_lock_views.lock_now, name="lock_now"),
    path("api/chat-passcode/", chat_lock_views.change_passcode, name="change_chat_passcode"),
    path("api/chat-passcode/reset/", chat_lock_views.request_passcode_reset, name="request_passcode_reset"),
    path("api/chat-passcode/reset/verify/", chat_lock_views.verify_passcode_reset, name="verify_passcode_reset"),
]