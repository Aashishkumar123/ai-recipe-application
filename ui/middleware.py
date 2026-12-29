from django.utils import translation

from .i18n import code_for, language_for


class InterfaceLanguageMiddleware:
    """Turns on the chosen interface language for the request (after sessions and auth)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        language = language_for(request)
        code = code_for(language)
        request.ui_language, request.ui_code = language, code
        translation.activate(code)
        response = self.get_response(request)
        response.headers.setdefault("Content-Language", code)
        translation.deactivate()
        return response
