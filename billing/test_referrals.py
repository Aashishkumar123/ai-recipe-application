from datetime import timedelta
from unittest.mock import MagicMock, patch

import stripe
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from authentication.models import Notification, User
from .models import DailyUsage, Referral, Subscription
from .plans import effective_plan, record_recipe
from .referrals import MAX_EARNED, REWARD_DAYS, SESSION_KEY, code_for, qualify
from .tests import STRIPE


def new_user(email, hours_old=0, **extra):
    user = User.objects.create_user(email=email, **extra)
    if hours_old:
        User.objects.filter(pk=user.pk).update(date_joined=timezone.now() - timedelta(hours=hours_old))
        user.refresh_from_db()
    return user


def reward_until(user):
    return Subscription.objects.get(user=user).reward_until


@override_settings(**STRIPE)
class ReferralTestCase(TestCase):
    def setUp(self):
        self.referrer = new_user("ann@example.com", hours_old=24 * 30, name="Ann Lee")
        self.code = code_for(self.referrer)

    def arrive(self, client=None, code=None):
        """A signed-out visitor opens the invite link."""
        client = client or Client()
        client.get(reverse("invite_landing", kwargs={"code": code or self.code}))
        return client

    def join(self, email="bob@example.com", **extra):
        """Open the invite link, then sign in for the first time."""
        client = self.arrive()
        friend = new_user(email, **extra)
        client.force_login(friend)   # sends user_logged_in, like the OTP / Google / Apple views
        return client, friend

    def first_recipe(self, user):
        request = RequestFactory().post("/chat/api/message/")
        request.user = user
        record_recipe(request)


class InviteLinkTests(ReferralTestCase):
    def test_code_is_stable_and_readable(self):
        self.assertEqual(code_for(self.referrer), self.code)
        self.assertEqual(len(self.code), 8)
        self.assertFalse(set(self.code) & set("01lio"))

    def test_landing_remembers_the_code_and_shows_a_banner(self):
        client = self.arrive()
        self.assertEqual(client.session[SESSION_KEY], self.code)
        response = client.get("/chat/")
        self.assertContains(response, "Ann invited you to Recipe Chef")
        self.assertNotContains(response, "ann@example.com")

    def test_codes_are_case_insensitive(self):
        self.assertEqual(self.arrive(code=self.code.upper()).session[SESSION_KEY], self.code)

    def test_unknown_codes_are_ignored(self):
        client = self.arrive(code="nope1234")
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(client.get(reverse("invite_landing", kwargs={"code": "nope1234"})).status_code, 302)

    def test_signed_in_visitors_are_not_referred(self):
        client = Client()
        client.force_login(new_user("old@example.com", hours_old=1))
        self.arrive(client)
        self.assertNotIn(SESSION_KEY, client.session)

    def test_invite_page_shows_the_link(self):
        client = Client()
        client.force_login(self.referrer)
        response = client.get(reverse("billing_invite"))
        self.assertContains(response, f"/invite/{self.code}/")
        self.assertContains(response, f"Up to {MAX_EARNED} free months")


class FriendRewardTests(ReferralTestCase):
    def test_new_friend_gets_a_month_of_plus(self):
        client, friend = self.join()
        referral = Referral.objects.get()
        self.assertEqual((referral.referrer, referral.friend, referral.qualified_at), (self.referrer, friend, None))
        self.assertAlmostEqual(reward_until(friend), timezone.now() + timedelta(days=REWARD_DAYS), delta=timedelta(minutes=1))
        self.assertEqual(effective_plan(User.objects.get(pk=friend.pk)), "plus")
        self.assertTrue(Notification.objects.filter(user=friend, title__contains="free month of Plus").exists())
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertContains(client.get(reverse("billing")), "Free until")

    def test_email_code_sign_in_claims_the_referral(self):
        import json

        from authentication.models import EmailOTP
        client = self.arrive()
        client.post(reverse("request_otp"), json.dumps({"email": "eve@example.com"}), content_type="application/json")
        code = EmailOTP.objects.get(user__email="eve@example.com").code
        response = client.post(reverse("verify_otp"), json.dumps({"email": "eve@example.com", "code": code}),
                               content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Referral.objects.get().friend.email, "eve@example.com")

    def test_referrer_gets_nothing_until_the_friend_cooks(self):
        self.join()
        self.assertFalse(Subscription.objects.filter(user=self.referrer, reward_until__isnull=False).exists())

    def test_existing_accounts_cannot_be_referred(self):
        self.join(hours_old=48)
        self.assertFalse(Referral.objects.exists())

    def test_accounts_that_already_cooked_cannot_be_referred(self):
        client = self.arrive()
        friend = new_user("bob@example.com")
        DailyUsage.objects.create(user=friend, date=timezone.localdate(), recipes=1)
        client.force_login(friend)
        self.assertFalse(Referral.objects.exists())

    def test_no_self_referrals(self):
        client = self.arrive()
        User.objects.filter(pk=self.referrer.pk).update(date_joined=timezone.now())
        client.force_login(User.objects.get(pk=self.referrer.pk))
        self.assertFalse(Referral.objects.exists())

    def test_staff_accounts_are_not_referred(self):
        self.join(is_staff=True)
        self.assertFalse(Referral.objects.exists())

    def test_a_friend_is_only_referred_once(self):
        _, friend = self.join()
        other = new_user("cat@example.com", hours_old=24 * 30)
        client = self.arrive(code=code_for(other))
        client.force_login(friend)
        self.assertEqual(Referral.objects.get().referrer, self.referrer)


class ReferrerRewardTests(ReferralTestCase):
    def test_friends_first_recipe_earns_the_referrer_a_month(self):
        _, friend = self.join()
        self.first_recipe(friend)
        referral = Referral.objects.get()
        self.assertIsNotNone(referral.qualified_at)
        self.assertEqual(referral.referrer_reward, "plus_month")
        self.assertAlmostEqual(reward_until(self.referrer), timezone.now() + timedelta(days=REWARD_DAYS), delta=timedelta(minutes=1))
        note = Notification.objects.get(user=self.referrer)
        self.assertIn("Bob" if friend.name else "A friend", note.body)
        self.assertNotIn("bob@example.com", note.body)

    def test_later_recipes_do_not_earn_more(self):
        _, friend = self.join()
        self.first_recipe(friend)
        first = reward_until(self.referrer)
        self.first_recipe(friend)
        qualify(friend)
        self.assertEqual(reward_until(self.referrer), first)

    def test_months_stack(self):
        for email in ("bob@example.com", "cat@example.com"):
            _, friend = self.join(email)
            self.first_recipe(friend)
        self.assertAlmostEqual(reward_until(self.referrer), timezone.now() + timedelta(days=2 * REWARD_DAYS), delta=timedelta(minutes=1))

    def test_earning_stops_at_the_cap(self):
        friends = [new_user(f"f{i}@example.com") for i in range(MAX_EARNED)]
        for friend in friends:
            Referral.objects.create(referrer=self.referrer, friend=friend, qualified_at=timezone.now(), referrer_reward="plus_month")
        Subscription.objects.create(user=self.referrer, reward_until=timezone.now() + timedelta(days=10))
        _, friend = self.join("late@example.com")
        self.first_recipe(friend)
        self.assertEqual(Referral.objects.get(friend=friend).referrer_reward, "capped")
        self.assertLess(reward_until(self.referrer), timezone.now() + timedelta(days=11))
        self.assertTrue(Subscription.objects.get(user=friend).reward_until)   # the friend still gets theirs

    @patch("billing.services.client")
    def test_paying_referrers_get_stripe_credit(self, client):
        stripe_client = MagicMock()
        stripe_client.v1.prices.retrieve.return_value = MagicMock(unit_amount=800, currency="usd")
        client.return_value = stripe_client
        Subscription.objects.create(user=self.referrer, plan="pro", status="active",
                                    stripe_customer_id="cus_ann", stripe_subscription_id="sub_ann")
        _, friend = self.join()
        self.first_recipe(friend)
        stripe_client.v1.customers.balance_transactions.create.assert_called_once()
        args, kwargs = stripe_client.v1.customers.balance_transactions.create.call_args
        self.assertEqual(args[0], "cus_ann")
        self.assertEqual((kwargs["params"]["amount"], kwargs["params"]["currency"]), (-800, "usd"))
        self.assertEqual(Referral.objects.get().referrer_reward, "stripe_credit")
        self.assertIsNone(reward_until(self.referrer))
        self.assertIn("next bill", Notification.objects.get(user=self.referrer).body)

    @patch("billing.services.client")
    def test_stripe_failure_falls_back_to_free_plus_time(self, client):
        client.return_value.v1.prices.retrieve.side_effect = stripe.APIConnectionError("down")
        Subscription.objects.create(user=self.referrer, plan="plus", status="active",
                                    stripe_customer_id="cus_ann", stripe_subscription_id="sub_ann")
        _, friend = self.join()
        self.first_recipe(friend)
        self.assertEqual(Referral.objects.get().referrer_reward, "plus_month")
        self.assertIsNotNone(reward_until(self.referrer))


@override_settings(**STRIPE)
class RewardPlanTests(TestCase):
    def setUp(self):
        self.user = new_user("dan@example.com")

    def test_reward_gives_plus_and_expires(self):
        sub = Subscription.objects.create(user=self.user, reward_until=timezone.now() + timedelta(days=1))
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "plus")
        sub.reward_until = timezone.now() - timedelta(minutes=1)
        sub.save()
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "free")

    def test_reward_never_lowers_a_paid_plan(self):
        Subscription.objects.create(user=self.user, plan="pro", status="active", reward_until=timezone.now() + timedelta(days=5))
        self.assertEqual(effective_plan(User.objects.get(pk=self.user.pk)), "pro")
