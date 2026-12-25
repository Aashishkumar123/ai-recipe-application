from django.urls import path

from . import views

urlpatterns = [
    path("",          views.pricing,  name="billing"),
    path("checkout/", views.checkout, name="billing_checkout"),
    path("portal/",   views.portal,   name="billing_portal"),
    path("success/",  views.success,  name="billing_success"),
    path("webhook/",  views.webhook,  name="billing_webhook"),
    path("invite/",   views.invite,   name="billing_invite"),
]
