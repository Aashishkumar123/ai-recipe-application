"""Interface translations.

The app's language setting ("English", "Hindi", …, kept in the session and on the account) picks
the language of the whole interface, not just the AI's replies. English text is the key; each other
language has a JSON file in ui/locale/ mapping it to the translation ("{name}" placeholders are kept).
Missing entries fall back to English, and ui/tests.py fails when a wrapped string has no translation.

Templates: {% t "Save" %} · {% t "Hi {name}" name=user.name %} · {{ value|t }}
Python:    from ui.i18n import gettext as _t  →  _t("Saved")  (uses the request's language)
JS:        _t("Save") · _t("{n} items", {n: 3})   (static/i18n.js + the catalog at /i18n/<code>.js)
"""
import json
from hashlib import sha1
from pathlib import Path

from django.utils import translation

LOCALE_DIR = Path(__file__).parent / "locale"

# Setting value → language code (Django's codes, so dates, "3 days ago" etc. follow too)
LANGUAGES = {"English": "en", "Hindi": "hi", "Spanish": "es", "French": "fr", "Japanese": "ja"}
CODES = {code: name for name, code in LANGUAGES.items()}
DEFAULT = "English"


def code_for(language: str | None) -> str:
    return LANGUAGES.get(language or "", "en")


_loaded: dict[str, tuple[float, dict, str]] = {}   # code → (file mtime, catalog, version hash)


def _load(code: str) -> tuple[dict, str]:
    """The catalog and its version, re-read when the JSON file changes (no restart needed after an edit)."""
    path = LOCALE_DIR / f"{code}.json"
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return {}, "0"
    cached = _loaded.get(code)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    _loaded[code] = (mtime, data, sha1(raw).hexdigest()[:10])
    return data, _loaded[code][2]


def catalog(code: str) -> dict[str, str]:
    return {} if code == "en" else _load(code)[0]


def catalog_version(code: str) -> str:
    return "0" if code == "en" else _load(code)[1]


def translate(text: str, code: str | None = None, /, **values) -> str:
    code = code or translation.get_language() or "en"
    out = catalog(code.split("-")[0]).get(text) or text
    if values:
        try:
            out = out.format(**values)
        except (KeyError, IndexError, ValueError):
            out = text.format(**values)
    return out


def gettext(text: str, /, **values) -> str:
    """Translate into the active (request's) language."""
    return translate(text, None, **values)


def language_for(request) -> str:
    """The interface language: the session's choice, else the account's, else English."""
    lang = request.session.get("language") if hasattr(request, "session") else None
    if not lang:
        user = getattr(request, "user", None)
        lang = getattr(user, "language", "") if getattr(user, "is_authenticated", False) else ""
        if lang in LANGUAGES and hasattr(request, "session"):
            request.session["language"] = lang
    return lang if lang in LANGUAGES else DEFAULT


def user_code(user) -> str:
    """For emails and notifications made outside a request (cron jobs)."""
    return code_for(getattr(user, "language", "") or DEFAULT)
