from django.templatetags.static import static
from django.urls import path
from django.views.generic import RedirectView

from . import views

urlpatterns = [
    path("manifest.webmanifest", views.manifest,       name="pwa_manifest"),
    path("sw.js",                views.service_worker, name="pwa_service_worker"),
    path("offline/",             views.offline,        name="pwa_offline"),
    # Browsers and crawlers ask for /favicon.ico at the root even when a page names its own icon
    path("favicon.ico", RedirectView.as_view(url=static("icons/favicon.ico"), permanent=True)),
]
