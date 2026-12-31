"""JSON request bodies: every view that reads one can count on getting a JSON object.

POST/PUT/PATCH/DELETE requests sent as application/json:
- an empty body becomes "{}" (some buttons post nothing; also sent with no content type);
- a body that isn't valid JSON, or is JSON but not an object ([] , null, "x", 5), gets a 400
  {"error": "Invalid JSON"} before any view runs, instead of a 500 from data.get().
Webhooks that verify a signature over the raw bytes (Stripe) are left alone.
"""
import json

from django.http import JsonResponse

RAW_BODY_PATHS = ("/billing/webhook/",)
METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class JsonBodyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in METHODS and not request.path.startswith(RAW_BODY_PATHS):
            if request.content_type in ("", "application/json", "text/plain") and not request.body.strip():
                request._body = b"{}"   # nothing sent (with or without a JSON content type): an empty object
            elif request.content_type == "application/json":
                body = request.body
                try:
                    data = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    data = None
                if not isinstance(data, dict):
                    from ui.i18n import gettext as _t
                    return JsonResponse({"error": _t("Invalid JSON")}, status=400)
        return self.get_response(request)
