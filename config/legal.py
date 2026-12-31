"""Privacy Policy (/privacy/) and Terms of Service (/terms/): public pages, templates in templates/legal/.

The operator's name and contact email come from LEGAL_NAME / LEGAL_EMAIL in .env. Change UPDATED
whenever the text of either page changes.
"""
from datetime import date
from urllib.parse import urlparse

from django.conf import settings
from django.shortcuts import render
from django.views.decorators.http import require_GET

UPDATED = date(2026, 12, 31)


def _context() -> dict:
    return {
        "updated": UPDATED,
        "legal_name": settings.LEGAL_NAME,
        "legal_email": settings.LEGAL_EMAIL,
        "site_url": settings.SITE_URL,
        "site_host": urlparse(settings.SITE_URL).netloc or settings.SITE_URL,
    }


@require_GET
def privacy(request):
    return render(request, "legal/privacy.html", _context())


@require_GET
def terms(request):
    return render(request, "legal/terms.html", _context())
