import json

from django.test import TestCase
from django.urls import reverse

from authentication.models import User

from .recipe_pdf import build_pdf, parse_recipe_html

RECIPE = """<!-- allergens: milk,tree_nuts -->
<h1>🍽️ {title}</h1><div class="recipe-country-badge">India 🇮🇳</div>
<div class="recipe-meta"><div class="recipe-meta-item"><span class="recipe-meta-item-icon"><svg/></span>
<span class="recipe-meta-item-val">20 min</span><span class="recipe-meta-item-key">Prep</span></div>
<div class="recipe-meta-item"><span class="recipe-meta-item-val">4</span><span class="recipe-meta-item-key">Serves</span></div></div>
<p>{desc}</p>
<h2><span class="h2-icon">🧂</span><span class="h2-label">Ingredients</span></h2>
<div class="unit-toggle-wrap"><button>Metric</button></div>
<div class="ing-table-wrap"><table class="ing-table"><thead><tr><th>Qty</th><th>Ingredient</th><th>Prep</th></tr></thead><tbody>
<tr class="ing-row"><td class="ing-td ing-qty">200 g</td><td class="ing-td ing-name"><a href="#">{ing}</a></td><td class="ing-td ing-prep"><em>cubed</em></td></tr>
</tbody></table></div>
<h2><span class="h2-label">Instructions</span><button class="cook-now-btn">Cook Now</button></h2>
<ol><li data-step-text="{step}">{step}<div class="step-detail">tip text</div></li></ol>
<h2><span class="h2-label">Tips</span></h2><ul><li>Serve hot.</li></ul>
<h2><span class="h2-label">Nutrition</span></h2><div class="nutrition-panel"><div class="nutrition-card">
<span class="nutrition-value" data-nutrient="Calories">~350</span><span class="nutrition-dv">18% DV</span></div>
<div class="nutrition-split">Calories from…</div></div>
<div class="recipe-videos"><p class="recipe-videos-title">Watch &amp; Learn</p></div>"""


def recipe(title="Paneer Butter Masala", desc="Creamy and rich.", ing="paneer", step="Fry the onions until golden."):
    return RECIPE.format(title=title, desc=desc, ing=ing, step=step)


class ParseTests(TestCase):
    def test_reads_every_part_and_skips_extras(self):
        [r] = parse_recipe_html(recipe())
        self.assertEqual(r["title"], "Paneer Butter Masala")        # emoji dropped
        self.assertEqual(r["country"], "India")
        self.assertEqual(r["meta"], [("Prep", "20 min"), ("Serves", "4")])
        self.assertEqual(r["intro"], ["Creamy and rich."])
        self.assertEqual(r["allergens"], ["Milk", "Tree nuts"])
        sections = {s["heading"]: s["blocks"] for s in r["sections"]}
        self.assertEqual(list(sections), ["Ingredients", "Instructions", "Tips", "Nutrition"])
        self.assertEqual(sections["Ingredients"][0]["rows"], [{"qty": "200 g", "name": "paneer", "prep": "cubed", "missing": False}])
        self.assertEqual(sections["Instructions"][0]["items"], ["Fry the onions until golden."])   # no step tip
        self.assertEqual(sections["Nutrition"][0]["items"], [("Calories", "~350", "18% DV")])
        flat = json.dumps(r)
        for gone in ("Watch", "Metric", "Cook Now", "Calories from", "tip text"):
            self.assertNotIn(gone, flat)

    def test_several_recipes_and_meal_plans(self):
        two = f'<div class="recipe-block">{recipe()}</div><hr class="recipe-divider"><div class="recipe-block">{recipe(title="Dal")}</div>'
        self.assertEqual([r["title"] for r in parse_recipe_html(two)], ["Paneer Butter Masala", "Dal"])
        plan = ('<h1>Week plan</h1><table><thead><tr><th>Day</th><th>Lunch</th></tr></thead><tbody>'
                '<tr><td>Monday</td><td><button class="meal-plan-recipe-btn">Dal tadka</button><br><small>20 min</small></td></tr>'
                '</tbody></table>')
        [p] = parse_recipe_html(plan)
        table = p["sections"][0]["blocks"][0]
        self.assertEqual(table["head"], ["Day", "Lunch"])
        self.assertEqual(table["rows"], [["Monday", "Dal tadka 20 min"]])

    def test_meal_plan_with_times_calories_and_prep(self):
        plan = ('<h1>🗓️ 3-Day Meal Plan</h1><p class="mp-summary">About ~1,220 kcal a day</p>'
                '<table class="meal-plan-table"><thead><tr><th data-meal="day">Day</th><th data-meal="lunch">Lunch</th></tr></thead><tbody>'
                '<tr><td class="mp-day"><strong data-weekday="Thursday">Thursday</strong><span class="mp-day-kcal">~1,200 kcal</span></td>'
                '<td data-meal="lunch"><button class="meal-plan-recipe-btn">Rajma chawal</button><br><small>Filling and cheap</small>'
                '<span class="mp-meta">⏱ 30 min · 🔥 ~550 kcal</span></td></tr></tbody></table>'
                '<h2>🥡 Prep ahead</h2><ul class="mp-prep"><li>Soak the rajma overnight.</li></ul>')
        [p] = parse_recipe_html(plan)
        text = str(p)
        for part in ("Thursday", "~1,200 kcal", "Rajma chawal", "30 min", "~550 kcal", "Prep ahead", "Soak the rajma overnight."):
            self.assertIn(part, text)
        self.assertTrue(build_pdf([p], "3-Day Meal Plan").startswith(b"%PDF"))


class BuildTests(TestCase):
    def test_every_app_language_embeds_a_font_that_has_it(self):
        samples = {
            "Japanese": (recipe(title="パニールバターマサラ", ing="玉ねぎ", step="玉ねぎを炒めます。"), b"NotoSansJP"),
            "Hindi": (recipe(title="पनीर बटर मसाला", ing="प्याज़", step="प्याज़ को सुनहरा होने तक भूनें।"), b"NotoSansDevanagari"),
            "French": (recipe(title="Crème brûlée façon maison", ing="œufs"), b"NotoSans"),
        }
        for lang, (html, font) in samples.items():
            with self.subTest(lang):
                pdf = build_pdf(parse_recipe_html(html), lang)
                self.assertTrue(pdf.startswith(b"%PDF"))
                self.assertIn(font, pdf)

    def test_english_does_not_load_the_big_fonts(self):
        pdf = build_pdf(parse_recipe_html(recipe()), "x")
        self.assertNotIn(b"NotoSansJP", pdf)
        self.assertNotIn(b"NotoSansDevanagari", pdf)


class DownloadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(email="pdf2@example.com")
        self.client.force_login(self.user)

    def post(self, html, title):
        return self.client.post(reverse("download_pdf"), data=json.dumps({"html": html, "title": title}),
                                content_type="application/json")

    def test_non_latin_title_keeps_its_letters_in_the_file_name(self):
        res = self.post(recipe(title="パニール ラップ"), "パニール ラップ")
        self.assertEqual(res.status_code, 200)
        self.assertIn('filename="recipe.pdf"', res["Content-Disposition"])   # ASCII fallback
        self.assertIn("filename*=UTF-8''%E3%83%91", res["Content-Disposition"])

    def test_nothing_printable(self):
        self.assertEqual(self.post("<div class='recipe-videos'>x</div>", "x").status_code, 400)


class CreditTests(TestCase):
    def test_credit_and_site_link(self):
        pdf = build_pdf(parse_recipe_html(recipe()), "x", site_url="https://recipechef.example/")
        self.assertIn(b"/URI (https://recipechef.example)", pdf)

    def test_download_uses_site_url(self):
        from django.test import override_settings
        user = User.objects.create_user(email="pdf3@example.com")
        self.client.force_login(user)
        with override_settings(SITE_URL="https://recipechef.example"):
            res = self.client.post(reverse("download_pdf"), data=json.dumps({"html": recipe(), "title": "x"}),
                                   content_type="application/json")
        self.assertIn(b"/URI (https://recipechef.example)", res.content)
