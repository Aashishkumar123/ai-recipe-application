import json
from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from authentication.models import User
from billing.models import DailyUsage, Subscription
from cookbook.models import CookEvent, SavedRecipe

from .stats import _nice_ceiling, overview


def joined(email, days_ago=0, **extra):
    user = User.objects.create_user(email=email, **extra)
    User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(days=days_ago),
                                           trial_started_at=timezone.now() - timedelta(days=days_ago))
    user.refresh_from_db()
    return user


class DashboardAccessTests(TestCase):
    def test_signed_out_visitors_go_to_the_admin_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

    def test_customers_cannot_see_it(self):
        self.client.force_login(joined("cook@example.com"))
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_staff_see_it_and_the_menu_link(self):
        self.client.force_login(joined("admin@example.com", is_staff=True))
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Signups per day")
        self.assertContains(response, 'href="/dashboard/"')

    def test_unknown_period_falls_back_to_30_days(self):
        self.client.force_login(joined("admin@example.com", is_staff=True))
        self.assertEqual(self.client.get(reverse("dashboard"), {"days": "abc"}).context["stats"]["days"], 30)
        self.assertEqual(self.client.get(reverse("dashboard"), {"days": "12"}).context["stats"]["days"], 30)
        self.assertEqual(self.client.get(reverse("dashboard"), {"days": "7"}).context["stats"]["days"], 7)


class DashboardNumbersTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.ann = joined("ann@example.com", days_ago=0)
        self.bob = joined("bob@example.com", days_ago=2)
        self.cat = joined("cat@example.com", days_ago=40)      # before a 30-day window
        self.staff = joined("staff@example.com", days_ago=0, is_staff=True)

    def test_signups_per_day_skip_staff_and_older_accounts(self):
        stats = overview(30)
        self.assertEqual(stats["signups"]["total"], 2)
        by_day = {p["date"]: p["value"] for p in stats["signups"]["points"]}
        self.assertEqual(len(by_day), 30)
        self.assertEqual(by_day[self.today], 1)
        self.assertEqual(by_day[self.today - timedelta(days=2)], 1)

    def test_recipes_per_day_and_active_cooks(self):
        DailyUsage.objects.create(user=self.ann, date=self.today, recipes=3)
        DailyUsage.objects.create(user=self.bob, date=self.today, recipes=2)
        DailyUsage.objects.create(user=self.bob, date=self.today - timedelta(days=1), recipes=4)
        DailyUsage.objects.create(user=self.staff, date=self.today, recipes=50)   # ignored
        stats = overview(7)
        by_day = {p["date"]: p["value"] for p in stats["recipes"]["points"]}
        self.assertEqual(by_day[self.today], 5)
        self.assertEqual(by_day[self.today - timedelta(days=1)], 4)
        self.assertEqual(stats["recipes"]["total"], 9)
        self.assertEqual(stats["active_cooks"]["value"], 2)
        self.assertEqual(stats["recipes"]["peak"], 5)

    def test_change_against_the_previous_period(self):
        DailyUsage.objects.create(user=self.ann, date=self.today, recipes=6)
        DailyUsage.objects.create(user=self.ann, date=self.today - timedelta(days=8), recipes=4)
        change = overview(7)["recipes"]["change"]
        self.assertEqual(change, {"pct": 50, "up": True, "flat": False})

    @override_settings(STRIPE_SECRET_KEY="sk_test_123", FREE_TRIAL_DAYS=7)
    def test_conversion_counts_paying_customers_only(self):
        Subscription.objects.create(user=self.ann, plan="plus", interval="month", status="active")
        Subscription.objects.create(user=self.bob, plan="pro", status="canceled")              # not paying
        Subscription.objects.create(user=self.cat, plan="free", comp_plan="pro")              # comped
        Subscription.objects.create(user=self.staff, plan="pro", interval="year", status="active")  # staff
        conv = overview(30)["conversion"]
        self.assertEqual(conv["customers"], 3)
        self.assertEqual(conv["paid"], 1)
        self.assertEqual(conv["rate"], 33.3)
        self.assertEqual(conv["comped"], 1)
        self.assertEqual(conv["on_trial"], 1)       # bob, 2 days in
        self.assertEqual(conv["trial_ended"], 0)    # cat is comped
        self.assertEqual(conv["breakdown"], [{"label": "Plus · monthly", "count": 1}])
        this_week = next(c for c in conv["cohorts"] if c["week"] == self.today - timedelta(days=self.today.weekday()))
        self.assertEqual(this_week["paid"], 1 if self.ann.date_joined.date() >= this_week["week"] else 0)

    def test_most_cooked_groups_spellings_and_counts_people(self):
        for user, title in [(self.ann, "Chicken Tikka Masala"), (self.bob, "chicken tikka masala!"),
                            (self.ann, "Pad Thai"), (self.staff, "Pad Thai"), (self.staff, "Pad Thai")]:
            CookEvent.objects.create(user=user, title=title, dish_key=" ".join(title.lower().strip("!").split()))
        top = overview(30)["most_cooked"]
        self.assertEqual([(d["name"], d["count"], d["people"]) for d in top],
                         [("Chicken Tikka Masala", 2, 2), ("Pad Thai", 1, 1)])
        self.assertEqual(top[0]["pct"], 100)
        self.assertEqual(top[1]["pct"], 50)

    def test_most_saved_skips_meal_plans(self):
        SavedRecipe.objects.create(user=self.ann, title="Shakshuka", html="<p></p>")
        SavedRecipe.objects.create(user=self.bob, title="shakshuka", html="<p></p>")
        SavedRecipe.objects.create(user=self.bob, title="Week of dinners", html="<p></p>", kind="mealplan")
        self.assertEqual([(d["name"], d["count"]) for d in overview(30)["most_saved"]], [("Shakshuka", 2)])

    def test_axis_rounds_to_clean_numbers(self):
        self.assertEqual([_nice_ceiling(n) for n in (0, 3, 7, 23, 51, 340)], [0, 4, 8, 25, 60, 400])


class RecordCookedTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = joined("cook@example.com")
        self.client.force_login(self.user)

    def post(self, body):
        return self.client.post(reverse("cookbook_cooked"), data=json.dumps(body), content_type="application/json")

    def test_records_a_cook(self):
        response = self.post({"title": "  Chicken  Tikka Masala ", "source": "cook_mode"})
        self.assertEqual(response.json(), {"recorded": True})
        event = CookEvent.objects.get()
        self.assertEqual((event.title, event.dish_key, event.source), ("Chicken Tikka Masala", "chicken tikka masala", "cook_mode"))

    def test_same_dish_again_soon_counts_once(self):
        self.post({"title": "Pad Thai", "source": "cook_mode"})
        self.assertEqual(self.post({"title": "pad thai", "source": "button"}).json(), {"recorded": False})
        CookEvent.objects.update(created_at=timezone.now() - timedelta(hours=7))
        self.assertEqual(self.post({"title": "Pad Thai"}).json(), {"recorded": True})
        self.assertEqual(CookEvent.objects.count(), 2)

    def test_needs_a_title_and_a_known_source(self):
        self.assertEqual(self.post({"title": "  "}).status_code, 400)
        self.post({"title": "Ramen", "source": "hacked"})
        self.assertEqual(CookEvent.objects.get().source, "button")

    def test_signed_out_requests_are_refused(self):
        self.client.logout()
        self.assertNotEqual(self.post({"title": "Ramen"}).status_code, 200)
        self.assertFalse(CookEvent.objects.exists())
