import json

from django.http import Http404, HttpResponse
from django.views.decorators.cache import cache_control

from .i18n import CODES, catalog


@cache_control(public=True, max_age=31536000, immutable=True)   # the URL carries the catalog's hash
def catalog_js(request, code):
    if code not in CODES or code == "en":
        raise Http404
    body = "window.I18N_CATALOG=" + json.dumps(catalog(code), ensure_ascii=False, separators=(",", ":")) + ";"
    return HttpResponse(body, content_type="text/javascript; charset=utf-8")
