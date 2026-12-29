import json
import re

from django.template import Context, Template
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from authentication.models import User

from .extract import collect, placeholders
from .i18n import CODES, catalog, translate

LANGS = [c for c in CODES if c != "en"]


class CatalogTests(TestCase):
    """Every interface string has a translation in every language, with the same placeholders and markup."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.keys = collect()

    def test_every_string_is_translated(self):
        for code in LANGS:
            with self.subTest(code):
                missing = sorted(k for k in self.keys if not catalog(code).get(k))
                self.assertEqual(missing, [], f"{len(missing)} strings missing in ui/locale/{code}.json "
                                              "(run `manage.py ui_strings` to list them)")

    def test_placeholders_and_markup_match(self):
        tags = re.compile(r"</?(?:a|strong|em|span)\b")
        for code in LANGS:
            for key, value in catalog(code).items():
                with self.subTest(code=code, key=key):
                    self.assertEqual(placeholders(key), placeholders(value))
                    self.assertEqual(sorted(tags.findall(key)), sorted(tags.findall(value)))


class TranslateTests(TestCase):
    def test_fallback_and_values(self):
        self.assertEqual(translate("Not a real key {n}", "hi", n=3), "Not a real key 3")
        self.assertEqual(translate("{n} min", "ja", n=5), "5分")
        # a value named like the language argument doesn't clash
        self.assertIn("123456", translate("Your verification code is: {code}", "fr", code="123456"))

    def test_template_tags(self):
        tpl = Template('{% t "Save" %}|{% tn n "{n} item" "{n} items" %}|{% th "Sharing is paused because your plan '
                       'no longer includes Pro. Nothing has been deleted. <a>Upgrade to Pro</a> to switch it back on '
                       'for everyone." href="/billing/" %}|{{ plan|t }}')
        with translation.override("es"):
            out = tpl.render(Context({"n": 2, "plan": "Free trial"}))
        save, items, sentence, plan = out.split("|")
        self.assertEqual(save, "Guardar")
        self.assertEqual(items, "2 artículos")
        self.assertIn('<a href="/billing/">Pásate a Pro</a>', sentence)
        self.assertEqual(plan, "Prueba gratis")

    def test_th_escapes_values(self):
        out = Template('{% th "You\'re in “{name}”. Leave it first (on your <a>household page</a>) to join this one." '
                       'href="/h/" name=name %}').render(Context({"name": "<b>x</b>"}))
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", out)
        self.assertIn('<a href="/h/">', out)


class InterfaceLanguageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="lang@example.com")
        self.client.force_login(self.user)

    def set_language(self, language):
        return self.client.post(reverse("set_language"), data=json.dumps({"language": language}),
                                content_type="application/json")

    def test_whole_page_follows_the_setting(self):
        self.assertEqual(self.set_language("Japanese").status_code, 200)
        page = self.client.get(reverse("chat")).content.decode()
        self.assertIn('<html lang="ja"', page)
        self.assertIn("マイレシピ", page)                    # sidebar
        self.assertIn("/i18n/ja.js?v=", page)               # script translations
        self.user.refresh_from_db()
        self.assertEqual(self.user.language, "Japanese")    # kept on the account (emails, new browsers)

    def test_new_session_uses_the_account_language(self):
        self.user.language = "Hindi"
        self.user.save()
        self.client.logout()
        self.client.force_login(self.user)
        self.assertIn('<html lang="hi"', self.client.get(reverse("chat")).content.decode())

    def test_api_errors_are_translated(self):
        self.set_language("French")
        res = self.client.post(reverse("rename_chat"), data=json.dumps({}), content_type="application/json")
        self.assertIn("requis", res.json()["error"])

    def test_catalog_script(self):
        res = self.client.get(reverse("i18n_catalog", args=["hi"]))
        self.assertEqual(res.status_code, 200)
        self.assertIn("window.I18N_CATALOG=", res.content.decode())
        self.assertEqual(self.client.get(reverse("i18n_catalog", args=["xx"])).status_code, 404)
