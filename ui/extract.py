"""Collect every interface string that needs a translation (used by ui/tests.py and `manage.py ui_strings`).

Sources: {% t %} / {% tn %} / {% th %} in templates, _t() / _tn() in scripts (static/*.js and inline
<script> in templates), _t() / gettext() and user-facing exception messages in Python, and the labels
that Python hands to templates through |t (plans, diets, aisles, …).
"""
import ast
import re
from pathlib import Path

from django.conf import settings

ROOT = Path(settings.BASE_DIR)
PY_DIRS = ("ai_recipe_app", "authentication", "billing", "cookbook", "integrations", "shopping", "ui", "pwa")
# Exceptions whose message is shown to the user (translated where it's returned)
USER_ERRORS = {"RecipeImportError", "TodoistError", "WebhookURLError", "HouseholdError"}

_STR = r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\''
TPL_T = re.compile(r"\{%\s*(?:t|th)\s+(?:" + _STR + ")")
TPL_TN = re.compile(r"\{%\s*tn\s+\S+\s+(?:" + _STR + r")\s+(?:" + _STR + ")")
JS_T = re.compile(r"(?<![\w$.])_t\(\s*(?:" + _STR + ")")
JS_TN = re.compile(r"(?<![\w$.])_tn\([^,()]*(?:\([^()]*\))?[^,()]*,\s*(?:" + _STR + r")\s*,\s*(?:" + _STR + ")")


def _js_unescape(s: str, quote: str = '"') -> str:
    try:
        return ast.literal_eval(quote + s + quote)
    except (ValueError, SyntaxError):
        return s


def _js(m, start=1) -> str:
    """The string in a "…" | '…' match pair, with JS escapes undone."""
    if m.group(start) is not None:
        return _js_unescape(m.group(start), '"')
    return _js_unescape(m.group(start + 1), "'")


def _pick(m, start=1):
    return m.group(start) if m.group(start) is not None else m.group(start + 1)


def _from_templates(keys: set):
    for path in (ROOT / "templates").rglob("*.html"):
        _scan_text(path.read_text(encoding="utf-8"), keys, template=True)
    for path in (ROOT / "templates").rglob("*.txt"):
        _scan_text(path.read_text(encoding="utf-8"), keys, template=True)


def _scan_text(text: str, keys: set, template: bool):
    if template:
        for m in TPL_T.finditer(text):
            keys.add(_pick(m))
        for m in TPL_TN.finditer(text):
            keys.add(_pick(m, 1))
            keys.add(_pick(m, 3))
    for m in JS_T.finditer(text):
        keys.add(_js(m))
    for m in JS_TN.finditer(text):
        keys.add(_js(m, 1))
        keys.add(_js(m, 3))


def _from_scripts(keys: set):
    for path in (ROOT / "static").glob("*.js"):
        _scan_text(path.read_text(encoding="utf-8"), keys, template=False)


def _const(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _from_python(keys: set):
    for d in PY_DIRS:
        for path in (ROOT / d).rglob("*.py"):
            if "migrations" in path.parts or path.name.startswith("test"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                if name in ("_t", "gettext") or name in USER_ERRORS:
                    if (s := _const(node.args[0])) is not None:
                        keys.add(s)
                elif name == "_notify" and len(node.args) >= 3:   # billing.referrals: (user, title, body)
                    keys.update(s for a in node.args[1:3] if (s := _const(a)) is not None)


def _python_labels(keys: set):
    """Labels templates show through |t."""
    from ai_recipe_app.llm_models import PROVIDERS
    from authentication.diet import ALLERGENS, DIETS
    from authentication.models import User
    from authentication.notify import PREFS
    from authentication.views import CUISINE_OPTIONS
    from billing.plans import FEATURE_NAMES, PLANS
    from context_processors import SIDEBAR_SECTIONS
    from shopping.aisles import AISLES

    for plan in PLANS.values():
        keys.add(plan["name"])
        keys.update(plan["features"])
    keys.update(["Admin", "Plus", "Pro", "Free"])
    keys.update(FEATURE_NAMES.values())
    keys.update(label for label, *_ in ALLERGENS.values())
    keys.update(label for label, *_ in DIETS.values())
    keys.update(label for label, _ in AISLES.values())
    keys.update(label for _, label in CUISINE_OPTIONS)
    keys.update(label for _, label in User.SKILL_CHOICES)
    keys.update(label for _, label in User.RETENTION_CHOICES)
    keys.update(label for _, label in SIDEBAR_SECTIONS)
    keys.update(label for _, label in PREFS.values())
    keys.update(note for *_, models in PROVIDERS.values() for _, _, note, _ in models if note)
    keys.add("Recipe Chef default")


def collect() -> set[str]:
    keys: set[str] = set()
    _from_templates(keys)
    _from_scripts(keys)
    _from_python(keys)
    _python_labels(keys)
    return {k for k in keys if k and re.search(r"[A-Za-z]", k)}


def placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text))
