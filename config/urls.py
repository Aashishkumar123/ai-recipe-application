"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView

from billing.views import invite_landing
from config import legal
from ui.views import catalog_js

urlpatterns = [
    # The chat page is the front page (there's no separate landing page); query strings are kept
    path('', RedirectView.as_view(url="/chat/", query_string=True), name="home"),
    path('admin/', admin.site.urls),
    path('privacy/', legal.privacy, name="privacy"),
    path('terms/',   legal.terms,   name="terms"),
    path('auth/', include("authentication.urls")),
    path('chat/', include("ai_recipe_app.urls")),
    path('integrations/', include("integrations.urls")),
    path('lists/', include("shopping.urls")),
    path('household/', include("shopping.household_urls")),
    path('cookbook/', include("cookbook.urls")),
    path('billing/', include("billing.urls")),
    path('invite/<str:code>/', invite_landing, name="invite_landing"),
    path('dashboard/', include("dashboard.urls")),
    path('i18n/<str:code>.js', catalog_js, name="i18n_catalog"),
    path('', include("pwa.urls")),
    path('', include("cookbook.public_urls")),   # /r/<code>/ and /c/<code>/ share links
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
