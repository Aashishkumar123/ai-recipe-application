import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.http import require_GET

SW_TEMPLATE = Path(settings.BASE_DIR) / "templates" / "pwa" / "sw.js"


def _sw_version() -> str:
    """Changes whenever the service worker source changes, so old caches get cleared on activate."""
    return hashlib.sha256(SW_TEMPLATE.read_bytes()).hexdigest()[:12]


@require_GET
def manifest(request):
    data = {
        "name": "Recipe Chef",
        "short_name": "Recipe Chef",
        "description": "AI recipes, meal plans, shopping lists and your pantry.",
        "id": "/chat/",
        "start_url": "/chat/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#ff2056",
        "categories": ["food", "lifestyle"],
        "icons": [
            {"src": static("icons/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("icons/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("icons/maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "My Recipes", "url": "/cookbook/", "icons": [{"src": static("icons/icon-192.png"), "sizes": "192x192"}]},
            {"name": "Cook from my pantry", "url": "/chat/?pantry=1", "icons": [{"src": static("icons/icon-192.png"), "sizes": "192x192"}]},
        ],
    }
    response = JsonResponse(data)
    response["Content-Type"] = "application/manifest+json"
    return response


@require_GET
def service_worker(request):
    """Served from the site root so its scope covers every page."""
    response = render(request, "pwa/sw.js", {
        "version": _sw_version(),
        "precache": json.dumps([
            "/offline/",
            static("icons/icon-192.png"),
            static("icons/apple-touch-icon.png"),
        ]),
    }, content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


@require_GET
def offline(request):
    return render(request, "pwa/offline.html")
