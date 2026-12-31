import json
from unittest.mock import MagicMock, patch

import stripe
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from authentication.models import Notification, User
from .models import DailyUsage, Subscription
from .plans import can, effective_plan

STRIPE = {
    "STRIPE_SECRET_KEY": "sk_test_123", "STRIPE_WEBHOOK_SECRET": "whsec_123",
    "STRIPE_PRICE_PLUS_MONTHLY": "price_plus_m", "STRIPE_PRICE_PLUS_YEARLY": "price_plus_y",
    "STRIPE_PRICE_PRO_MONTHLY": "price_pro_m", "STRIPE_PRICE_PRO_YEARLY": "price_pro_y",
    "OTHER_MODELS_ENABLED": True,   # the model-gating tests need the other providers switched on
    "PAID_PLANS_ENABLED": True,     # and the checkout tests need Plus / Pro on sale
    "ANTHROPIC_API_KEY": "sk-ant", "OPENAI_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": "",
    "OPENAI_MODELS": "", "ANTHROPIC_MODELS": "", "GOOGLE_MODELS": "", "MISTRAL_MODELS": "",
}


def stripe_subscription(customer="cus_1", price="price_pro_m", status="active", period_end=1_900_000_000, cancel=False):
    return stripe.Subscription.construct_from({
        "id": "sub_1", "object": "subscription", "customer": customer, "status": status,
        "cancel_at_period_end": cancel,
        "items": {"object": "list", "data": [{"id": "si_1", "object": "subscription_item",
                                              "current_period_end": period_end, "price": {"id": price, "object": "price"}}]},
    }, "sk_test_123")


class BillingTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(email="payer@example.com")
        self.client.force_login(self.user)

    def subscribe(self, plan="pro", status="active", **extra):
        return Subscription.objects.update_or_create(user=self.user, defaults={
            "plan": plan, "status": status, "stripe_customer_id": "cus_1", "stripe_subscription_id": "sub_1", **extra})[0]

    def post(self, name, body=None, **kwargs):
        return self.client.post(reverse(name, kwargs=kwargs), data=json.dumps(body or {}), content_type="application/json")


class BillingDisabledTests(BillingTestCase):
    @override_settings(STRIPE_SECRET_KEY="")
    def test_everyone_gets_everything_without_stripe(self):
        self.assertEqual(effective_plan(self.user), "pro")
        self.assertTrue(can(self.user, "integrations"))
        response = self.client.get(reverse("billing"))
        self.assertContains(response, "Billing isn't switched on yet")


@override_settings(**STRIPE)
class PlanTests(BillingTestCase):
    def test_new_users_are_free(self):
        self.assertEqual(effective_plan(self.user), "free")
        self.assertFalse(can(self.user, "ai_planning"))

    def test_paid_statuses(self):
        self.subscribe("plus", "active")
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "plus")
        self.subscribe("plus", "past_due")      # Stripe still retrying the card
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "plus")
        self.subscribe("plus", "canceled")
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "free")

    def test_comp_plan_wins(self):
        self.subscribe("plus", "canceled", comp_plan="pro")
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "pro")


@override_settings(**STRIPE)
class DailyLimitTests(BillingTestCase):
    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_free_limit_then_upgrade_message(self, _stream):
        for _ in range(10):
            self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)
        response = self.post("message", {"message": "soup"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("all 10 recipes for today on your free trial", response.json()["error"])
        self.assertEqual(response.json()["upgrade_url"], "/billing/")

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_deleting_chats_does_not_reset_the_count(self, _stream):
        DailyUsage.objects.create(user=self.user, date=timezone.localdate(), recipes=10)
        from ai_recipe_app.models import Chat
        Chat.objects.filter(user=self.user).delete()
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 429)

    @override_settings(ANON_FREE_MESSAGES=100)   # the sign-in prompt would otherwise come first
    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_anonymous_users_counted_per_session(self, _stream):
        anon = Client()
        for _ in range(10):
            anon.post(reverse("message"), data=json.dumps({"message": "soup"}), content_type="application/json")
        response = anon.post(reverse("message"), data=json.dumps({"message": "soup"}), content_type="application/json")
        self.assertEqual(response.status_code, 429)

    def test_pro_fair_use_message_has_no_upgrade(self):
        self.subscribe("pro")
        DailyUsage.objects.create(user=self.user, date=timezone.localdate(), recipes=300)
        response = self.post("message", {"message": "soup"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("fair-use", response.json()["error"])
        self.assertEqual(response.json()["upgrade_url"], "")


@override_settings(**STRIPE)
class GatingTests(BillingTestCase):
    def test_models_by_plan(self):
        response = self.post("set_model", {"model": "anthropic:claude-sonnet-5-5"})
        self.assertEqual(response.status_code, 402)
        self.subscribe("plus")
        self.assertEqual(self.post("set_model", {"model": "anthropic:claude-sonnet-5-5"}).status_code, 200)
        response = self.post("set_model", {"model": "anthropic:claude-opus-5-5"})
        self.assertEqual(response.status_code, 402)
        self.assertIn("part of Pro", response.json()["error"])

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_locked_model_falls_back_to_default(self, stream):
        response = self.post("message", {"message": "soup", "model": "anthropic:claude-opus-5-5"})
        b"".join(response.streaming_content)   # the stream runs lazily
        self.assertEqual(stream.call_args.kwargs["model_key"], "default")

    def test_picker_marks_locked_models(self):
        self.subscribe("plus")
        page = self.client.get(reverse("chat")).content.decode()
        self.assertIn('data-locked="pro"', page)
        self.assertNotIn('data-model="anthropic:claude-sonnet-5-5" data-label="Claude Sonnet 5.5"\n                            class="model-picker-option is-locked', page)

    def test_ai_planning_needs_plus(self):
        response = self.post("shopping_meal_plan_items", {"title": "Plan", "days": [{"day": "Mon", "dinner": "Dal"}]})
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.json()["required_plan"], "plus")

    def test_integrations_need_pro(self):
        self.subscribe("plus")
        self.assertEqual(self.post("integrations_todoist_connect", {"token": "x"}).status_code, 402)
        self.assertEqual(self.post("integrations_calendar", {"action": "enable"}).status_code, 402)
        self.assertEqual(self.post("integrations_calendar", {"action": "disable"}).status_code, 200)   # cleanup allowed

    def test_feed_and_api_stop_when_plan_lapses(self):
        from integrations.models import UserIntegrations
        self.subscribe("pro")
        integration = UserIntegrations.for_user(self.user)
        integration.rotate_calendar_token()
        token = integration.rotate_api_token()
        feed = f"/integrations/calendar/{integration.calendar_token}.ics"
        self.assertEqual(self.client.get(feed).status_code, 200)
        self.subscribe("pro", "canceled")
        self.assertEqual(self.client.get(feed).status_code, 404)
        api = Client().get(reverse("api_v1_chats"), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(api.status_code, 402)


@override_settings(**STRIPE)
@patch("billing.services.client")
class StripeFlowTests(BillingTestCase):
    def test_checkout_creates_customer_and_session(self, client):
        stripe_client = client.return_value
        stripe_client.v1.customers.create.return_value = MagicMock(id="cus_new")
        stripe_client.v1.checkout.sessions.create.return_value = MagicMock(url="https://checkout.stripe.com/c/1")
        response = self.post("billing_checkout", {"plan": "pro", "interval": "yearly"})
        self.assertEqual(response.json()["url"], "https://checkout.stripe.com/c/1")
        params = stripe_client.v1.checkout.sessions.create.call_args.kwargs["params"]
        self.assertEqual(params["line_items"], [{"price": "price_pro_y", "quantity": 1}])
        self.assertEqual(params["customer"], "cus_new")
        self.assertEqual(params["mode"], "subscription")
        self.assertIn("{CHECKOUT_SESSION_ID}", params["success_url"])
        self.assertEqual(Subscription.objects.get(user=self.user).stripe_customer_id, "cus_new")

    def test_existing_subscribers_go_to_portal(self, client):
        self.subscribe("plus")
        client.return_value.v1.billing_portal.sessions.create.return_value = MagicMock(url="https://billing.stripe.com/p/1")
        response = self.post("billing_checkout", {"plan": "pro", "interval": "monthly"})
        self.assertEqual(response.json()["url"], "https://billing.stripe.com/p/1")
        client.return_value.v1.checkout.sessions.create.assert_not_called()

    def test_unknown_plan_rejected(self, client):
        self.assertEqual(self.post("billing_checkout", {"plan": "gold", "interval": "monthly"}).status_code, 400)

    def test_webhook_syncs_subscription(self, client):
        Subscription.objects.create(user=self.user, stripe_customer_id="cus_1")
        event = stripe.Event.construct_from({"id": "evt_1", "type": "customer.subscription.updated",
                                             "data": {"object": stripe_subscription(price="price_plus_y")}}, "sk")
        client.return_value.construct_event.return_value = event
        response = Client().post(reverse("billing_webhook"), data="{}", content_type="application/json", HTTP_STRIPE_SIGNATURE="t=1,v1=x")
        self.assertEqual(response.status_code, 200)
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.plan, sub.interval, sub.status), ("plus", "year", "active"))
        self.assertEqual(sub.current_period_end.year, 2030)
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "plus")

    def test_webhook_cancellation_drops_to_free(self, client):
        self.subscribe("pro")
        event = stripe.Event.construct_from({"id": "evt_2", "type": "customer.subscription.deleted",
                                             "data": {"object": stripe_subscription(status="canceled")}}, "sk")
        client.return_value.construct_event.return_value = event
        Client().post(reverse("billing_webhook"), data="{}", content_type="application/json", HTTP_STRIPE_SIGNATURE="x")
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "free")

    def test_webhook_rejects_bad_signature(self, client):
        client.return_value.construct_event.side_effect = stripe.SignatureVerificationError("bad", "sig")
        response = Client().post(reverse("billing_webhook"), data="{}", content_type="application/json", HTTP_STRIPE_SIGNATURE="x")
        self.assertEqual(response.status_code, 400)

    def test_payment_failed_notifies_user(self, client):
        self.subscribe("pro")
        event = stripe.Event.construct_from({"id": "evt_3", "type": "invoice.payment_failed",
                                             "data": {"object": {"object": "invoice", "customer": "cus_1"}}}, "sk")
        client.return_value.construct_event.return_value = event
        Client().post(reverse("billing_webhook"), data="{}", content_type="application/json", HTTP_STRIPE_SIGNATURE="x")
        self.assertTrue(Notification.objects.filter(user=self.user, title__icontains="payment").exists())

    def test_success_page_syncs_immediately(self, client):
        Subscription.objects.create(user=self.user, stripe_customer_id="cus_1")
        session = stripe.checkout.Session.construct_from({"id": "cs_1", "object": "checkout.session",
                                                          "subscription": stripe_subscription(price="price_pro_m")}, "sk")
        client.return_value.v1.checkout.sessions.retrieve.return_value = session
        response = self.client.get(reverse("billing_success") + "?session_id=cs_1")
        self.assertRedirects(response, "/billing/?upgraded=1", fetch_redirect_response=False)
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "pro")

    def test_pricing_page_shows_prices_and_plan(self, client):
        client.return_value.v1.prices.retrieve.return_value = MagicMock(unit_amount=800, currency="usd")
        from django.core.cache import cache
        cache.clear()
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "$8 / month")
        self.assertContains(page, "Get Pro")


@override_settings(**{**STRIPE, "STRIPE_PRICE_PLUS_MONTHLY": "$5", "STRIPE_WEBHOOK_SECRET": "acct_123"})
class SetupWarningTests(BillingTestCase):
    @patch("billing.services.client")
    def test_amounts_instead_of_price_ids_are_flagged(self, client):
        from django.core.cache import cache
        cache.clear()
        client.return_value.v1.prices.retrieve.return_value = MagicMock(unit_amount=1500, currency="usd")
        self.user.is_staff = True
        self.user.save()
        page = self.client.get(reverse("billing"))
        self.assertContains(page, "STRIPE_PRICE_PLUS_MONTHLY must be a Stripe Price ID")
        self.assertContains(page, "STRIPE_WEBHOOK_SECRET must be a webhook signing secret")
        client.return_value.v1.prices.retrieve.assert_called()          # the valid IDs are still looked up
        called = [c.args[0] for c in client.return_value.v1.prices.retrieve.call_args_list]
        self.assertNotIn("$5", called)                                    # the bad one is never sent to Stripe

    def test_warning_hidden_from_customers(self):
        self.assertNotContains(self.client.get(reverse("billing")), "Stripe setup needs fixing")


@override_settings(**STRIPE)
class AdminAccessTests(BillingTestCase):
    def make_admin(self, **flags):
        for k, v in (flags or {"is_staff": True}).items():
            setattr(self.user, k, v)
        self.user.save()

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_admin_has_no_daily_limit(self, _stream):
        self.make_admin()
        DailyUsage.objects.create(user=self.user, date=timezone.localdate(), recipes=5000)
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)

    def test_superuser_counts_as_admin_and_gets_everything(self):
        from .plans import can, daily_limit, effective_plan
        self.make_admin(is_superuser=True)
        self.assertEqual(effective_plan(self.user), "pro")
        self.assertTrue(can(self.user, "integrations"))
        self.assertIsNone(daily_limit(self.user))

    def test_admin_can_pick_any_model(self):
        self.make_admin()
        self.assertEqual(self.post("set_model", {"model": "anthropic:claude-opus-5-5"}).status_code, 200)

    @patch("billing.services.price_display", return_value="$5 / month")
    def test_pricing_page_shows_unlimited(self, _price):
        self.make_admin()
        page = self.client.get(reverse("billing")).content.decode()
        self.assertIn("unlimited", page)
        self.assertIn("Admin account", page)

    def test_regular_users_still_limited(self):
        from .plans import daily_limit, is_admin
        self.assertFalse(is_admin(self.user))
        self.assertEqual(daily_limit(self.user), 10)


@override_settings(**STRIPE, FREE_TRIAL_DAYS=7)
class FreeTrialTests(BillingTestCase):
    def age(self, days):
        from datetime import timedelta
        User.objects.filter(pk=self.user.pk).update(trial_started_at=timezone.now() - timedelta(days=days))
        self.user.refresh_from_db()

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_trial_then_upgrade_needed(self, _stream):
        from .plans import trial_days_left
        self.assertEqual(trial_days_left(self.user), 7)
        self.age(6.5)
        self.assertEqual(trial_days_left(self.user), 1)
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)
        self.age(7)
        self.assertEqual(trial_days_left(self.user), 0)
        response = self.post("message", {"message": "soup"})
        self.assertEqual(response.status_code, 429)
        self.assertTrue(response.json()["trial_ended"])
        self.assertIn("7-day free trial has ended", response.json()["error"])
        self.assertEqual(response.json()["upgrade_url"], "/billing/")

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_paid_comped_and_admin_accounts_are_not_on_trial(self, _stream):
        from .plans import trial_days_left
        self.age(30)
        self.subscribe("plus")
        self.assertIsNone(trial_days_left(self.user))
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)
        Subscription.objects.filter(user=self.user).update(status="canceled", comp_plan="pro")
        self.user.refresh_from_db()
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)
        Subscription.objects.filter(user=self.user).delete()
        self.user.is_staff = True
        self.user.save()
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_no_trial_when_billing_is_off(self, _stream):
        self.age(30)
        with self.settings(STRIPE_SECRET_KEY=""):
            self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)

    @patch("billing.services.price_display", return_value="$5 / month")
    def test_trial_shown_on_pages(self, _price):
        self.age(5.5)
        self.assertIn("Free trial: 2 days left", self.client.get(reverse("billing")).content.decode())
        self.assertIn("2 days left in your free trial", self.client.get(reverse("chat")).content.decode())
        self.age(8)
        self.assertIn("Your free trial has ended", self.client.get(reverse("chat")).content.decode())
        self.assertIn("free trial has ended", self.client.get(reverse("settings")).content.decode())

    def test_saved_things_stay_available_after_the_trial(self):
        self.age(30)
        self.assertEqual(self.client.get(reverse("cookbook")).status_code, 200)
        self.assertEqual(self.client.get("/lists/api/pantry/").status_code, 200)


@override_settings(**{**STRIPE, "PAID_PLANS_ENABLED": False})
class ComingSoonPlansTests(BillingTestCase):
    """PAID_PLANS_ENABLED off: Plus and Pro show as "Coming soon" and can't be bought."""

    @patch("billing.services.price_display", return_value="$5 / month")
    def test_pricing_page_marks_plus_and_pro_coming_soon(self, _price):
        page = self.client.get(reverse("billing")).content.decode()
        self.assertEqual(page.count("is-coming-soon"), 2)
        self.assertNotIn('billing-checkout-btn" data-plan', page)   # no Get Plus / Get Pro buttons
        self.assertIn("Plus and Pro are coming soon.", page)

    @patch("billing.services.checkout_url")
    def test_checkout_is_refused(self, checkout_url):
        response = self.post("billing_checkout", {"plan": "plus", "interval": "monthly"})
        self.assertEqual(response.status_code, 403)
        checkout_url.assert_not_called()

    @patch("ai_recipe_app.views.stream_recipe", side_effect=lambda *a, **k: iter(["{}"]))
    def test_no_trial_end_while_plans_are_coming_soon(self, _stream):
        from datetime import timedelta

        from .plans import trial_status
        User.objects.filter(pk=self.user.pk).update(trial_started_at=timezone.now() - timedelta(days=30))
        self.user.refresh_from_db()
        self.assertIsNone(trial_status(self.user))                       # no countdown anywhere
        self.assertEqual(self.post("message", {"message": "soup"}).status_code, 200)   # not locked out
        page = self.client.get(reverse("billing")).content.decode()
        self.assertNotIn("Free trial", page)

    def test_daily_limit_message_offers_no_upgrade(self):
        DailyUsage.objects.create(user=self.user, date=timezone.localdate(), recipes=10)
        response = self.post("message", {"message": "soup"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Come back tomorrow", response.json()["error"])
        self.assertEqual(response.json()["upgrade_url"], "")


class SignedOutPricingTests(TestCase):
    @override_settings(**STRIPE)
    @patch("billing.services.price_display", return_value="$5 / month")
    def test_free_card_offers_sign_up_not_your_plan(self, _price):
        page = Client().get(reverse("billing")).content.decode()
        self.assertIn('data-signin="signup"', page)
        self.assertNotIn("Current plan", page)
        self.assertNotIn("Your plan", page)
