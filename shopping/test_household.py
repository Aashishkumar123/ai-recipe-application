import json
from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from authentication.models import Notification, User
from billing.models import Subscription
from billing.tests import STRIPE

from . import household as hh
from .models import Household, HouseholdMember, PantryItem, ShoppingItem, ShoppingList


def make_user(email, name="", plan=None):
    user = User.objects.create_user(email=email, name=name)
    if plan:
        Subscription.objects.create(user=user, comp_plan=plan)
    return user


class HouseholdTestCase(TestCase):
    def setUp(self):
        self.ann = make_user("ann@example.com", "Ann Lee", plan="pro")
        self.bob = make_user("bob@example.com", "Bob Stone")
        self.cat = make_user("cat@example.com", "Cat")

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def post(self, client, name, body=None, **kwargs):
        return client.post(reverse(name, kwargs=kwargs), data=json.dumps(body or {}), content_type="application/json")

    def household(self, *members, owner=None):
        house = hh.create(owner or self.ann, "Flat 4")
        for member in members:
            hh.join(member, house)
        house.refresh_from_db()
        return house

    def version(self, house):
        return Household.objects.get(pk=house.pk).version


class SharingRulesTests(HouseholdTestCase):
    def test_pantry_is_merged_on_join_and_amounts_add_up(self):
        PantryItem.objects.create(user=self.ann, name="Eggs", quantity="6")
        PantryItem.objects.create(user=self.bob, name="eggs", quantity="4", expires_on=timezone.localdate() + timedelta(days=2))
        PantryItem.objects.create(user=self.bob, name="Rice", quantity="1 kg")
        house = self.household(self.bob)

        pantry = {p.name: p for p in hh.pantry_for(self.bob)}
        self.assertEqual(set(pantry), {"Eggs", "Rice"})
        self.assertEqual(pantry["Eggs"].quantity, "10")
        self.assertEqual(pantry["Eggs"].expires_on, timezone.localdate() + timedelta(days=2))   # sooner date wins
        self.assertEqual(list(hh.pantry_for(self.ann)), list(hh.pantry_for(self.bob)))
        self.assertFalse(PantryItem.objects.filter(household__isnull=True).exists())
        self.assertEqual(house.members.count(), 2)

    def test_old_lists_stay_private_new_ones_are_shared(self):
        old = ShoppingList.objects.create(user=self.bob, name="Bob's old list")
        self.household(self.bob)
        ann = self.client_for(self.ann)
        bob = self.client_for(self.bob)

        self.assertEqual([sl["name"] for sl in ann.get(reverse("shopping_lists")).json()["lists"]], [])
        created = self.post(bob, "shopping_create_list", {"name": "Weekly shop", "items": ["Milk"]}).json()["list"]
        self.assertTrue(created["shared"])
        ann_lists = ann.get(reverse("shopping_lists")).json()["lists"]
        self.assertEqual([sl["name"] for sl in ann_lists], ["Weekly shop"])
        self.assertFalse(ann_lists[0]["mine"])
        self.assertEqual(ann_lists[0]["owner_name"], "Bob")
        self.assertEqual(ann_lists[0]["items"][0]["by"], "Bob")
        self.assertTrue(ShoppingList.objects.filter(pk=old.pk, household__isnull=True).exists())

    def test_members_edit_shared_lists_but_only_the_maker_deletes_or_unshares(self):
        self.household(self.bob)
        ann, bob = self.client_for(self.ann), self.client_for(self.bob)
        sl = self.post(bob, "shopping_create_list", {"name": "Party"}).json()["list"]

        added = self.post(ann, "shopping_add_items", {"items": ["Crisps"]}, list_id=sl["id"]).json()
        item_id = added["list"]["items"][0]["id"]
        self.assertEqual(self.post(ann, "shopping_update_item", {"checked": True}, item_id=item_id).status_code, 200)
        self.assertEqual(self.post(ann, "shopping_rename_list", {"name": "Big party"}, list_id=sl["id"]).status_code, 200)

        self.assertEqual(self.post(ann, "shopping_delete_list", list_id=sl["id"]).status_code, 403)
        self.assertEqual(self.post(ann, "shopping_update_list", {"shared": False}, list_id=sl["id"]).status_code, 403)
        self.assertEqual(self.post(bob, "shopping_update_list", {"shared": False}, list_id=sl["id"]).status_code, 200)
        self.assertEqual(self.post(ann, "shopping_add_items", {"items": ["Dip"]}, list_id=sl["id"]).status_code, 404)

    def test_ticking_a_shared_item_fills_the_shared_pantry(self):
        self.household(self.bob)
        ann, bob = self.client_for(self.ann), self.client_for(self.bob)
        sl = self.post(ann, "shopping_create_list", {"name": "Shop", "items": ["2 lemons"]}).json()["list"]
        self.post(bob, "shopping_update_item", {"checked": True}, item_id=sl["items"][0]["id"])

        names = [i["name"] for i in ann.get(reverse("pantry")).json()["items"]]
        self.assertEqual(names, ["lemons"])
        self.assertEqual(PantryItem.objects.get().household.name, "Flat 4")

    def test_outsiders_see_nothing(self):
        self.household(self.bob)
        sl = ShoppingList.objects.create(user=self.ann, name="Shared", household=hh.household_of(self.ann))
        item = ShoppingItem.objects.create(shopping_list=sl, text="Milk")
        pantry = PantryItem.objects.create(user=self.ann, household=sl.household, name="Salt")
        cat = self.client_for(self.cat)

        self.assertEqual(cat.get(reverse("shopping_lists")).json()["lists"], [])
        self.assertEqual(cat.get(reverse("pantry")).json()["items"], [])
        self.assertEqual(self.post(cat, "shopping_update_item", {"checked": True}, item_id=item.pk).status_code, 404)
        self.assertEqual(self.post(cat, "pantry_delete", item_id=pantry.pk).status_code, 404)

    def test_clear_pantry_only_clears_this_households(self):
        house = self.household(self.bob)
        PantryItem.objects.create(user=self.bob, household=house, name="Oats")
        PantryItem.objects.create(user=self.cat, name="Cat's tea")
        self.post(self.client_for(self.bob), "pantry_clear")
        self.assertEqual(list(PantryItem.objects.values_list("name", flat=True)), ["Cat's tea"])


class LeavingTests(HouseholdTestCase):
    def test_member_leaves_lists_go_with_them_pantry_stays(self):
        house = self.household(self.bob)
        bobs = ShoppingList.objects.create(user=self.bob, name="Bob's", household=house)
        anns = ShoppingList.objects.create(user=self.ann, name="Ann's", household=house)
        PantryItem.objects.create(user=self.bob, household=house, name="Pasta")

        hh.leave(self.bob)
        bobs.refresh_from_db()
        anns.refresh_from_db()
        self.assertIsNone(bobs.household)
        self.assertEqual(anns.household, house)
        self.assertEqual([p.name for p in hh.pantry_for(self.ann)], ["Pasta"])
        self.assertEqual(PantryItem.objects.get().user, self.ann)
        self.assertEqual(list(hh.pantry_for(self.bob)), [])
        self.assertEqual([sl.name for sl in hh.lists_for(self.bob)], ["Bob's"])

    def test_owner_leaving_hands_over_and_last_one_out_closes_it(self):
        house = self.household(self.bob, self.cat)
        hh.leave(self.ann)
        house.refresh_from_db()
        self.assertEqual(house.owner, self.bob)
        hh.leave(self.bob)
        hh.leave(self.cat)
        self.assertFalse(Household.objects.exists())

    def test_owner_deletes_household(self):
        house = self.household(self.bob)
        bobs = ShoppingList.objects.create(user=self.bob, name="Bob's", household=house)
        PantryItem.objects.create(user=self.bob, household=house, name="Pasta")
        with self.assertRaises(hh.HouseholdError):
            hh.dissolve(self.bob)
        hh.dissolve(self.ann)
        bobs.refresh_from_db()
        self.assertIsNone(bobs.household)
        self.assertEqual([p.name for p in hh.pantry_for(self.ann)], ["Pasta"])
        self.assertFalse(HouseholdMember.objects.exists())

    def test_removing_a_member(self):
        self.household(self.bob)
        response = self.post(self.client_for(self.bob), "household_remove_member", user_id=self.ann.pk)
        self.assertEqual(response.status_code, 403)
        response = self.post(self.client_for(self.ann), "household_remove_member", user_id=self.bob.pk)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(hh.household_of(self.bob))

    def test_deleting_an_account_keeps_the_shared_pantry(self):
        house = self.household(self.bob)
        PantryItem.objects.create(user=self.ann, household=house, name="Flour")
        client = self.client_for(self.ann)
        response = self.post(client, "delete_account", {"confirm": "ann@example.com"})
        self.assertEqual(response.status_code, 200)
        house.refresh_from_db()
        self.assertEqual(house.owner, self.bob)
        self.assertEqual([p.name for p in hh.pantry_for(self.bob)], ["Flour"])


@override_settings(**STRIPE)
class ProGateTests(HouseholdTestCase):
    def test_creating_needs_pro_joining_does_not(self):
        response = self.post(self.client_for(self.bob), "household_create", {"name": "Nope"})
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.json()["required_plan"], "pro")

        self.assertEqual(self.post(self.client_for(self.ann), "household_create", {"name": "Flat"}).status_code, 200)
        code = hh.household_of(self.ann).invite_code
        self.assertEqual(self.post(self.client_for(self.bob), "household_join_accept", code=code).status_code, 200)
        self.assertEqual(hh.household_of(self.bob).name, "Flat")

    def test_sharing_pauses_while_the_owner_is_not_on_pro(self):
        house = self.household(self.bob)
        ShoppingList.objects.create(user=self.ann, name="Ann's shared", household=house)
        ShoppingList.objects.create(user=self.bob, name="Bob's shared", household=house)
        PantryItem.objects.create(user=self.ann, household=house, name="Rice")
        Subscription.objects.filter(user=self.ann).update(comp_plan="")

        self.assertEqual([sl.name for sl in hh.lists_for(self.bob)], ["Bob's shared"])   # own lists stay
        self.assertEqual(list(hh.pantry_for(self.bob)), [])
        self.assertEqual(len(hh.lists_for(self.ann)), 2)                                # owner keeps everything
        self.assertTrue(hh.summary(self.bob)["paused"])

        Subscription.objects.filter(user=self.ann).update(comp_plan="pro")
        self.assertEqual(len(hh.lists_for(self.bob)), 2)


class JoinFlowTests(HouseholdTestCase):
    def test_full_household_and_second_household(self):
        house = self.household()
        for i in range(hh.MAX_MEMBERS - 1):
            hh.join(make_user(f"m{i}@example.com"), house)
        with self.assertRaises(hh.HouseholdError):
            hh.join(self.bob, house)
        other = hh.create(make_user("dan@example.com", plan="pro"), "Other")
        hh.join(self.cat, other)
        response = self.post(self.client_for(self.cat), "household_join_accept", code=house.invite_code)
        self.assertEqual(response.status_code, 400)

    def test_signed_out_visitor_gets_a_banner_after_signing_in(self):
        house = self.household()
        client = Client()
        page = client.get(reverse("household_join", kwargs={"code": house.invite_code}))
        self.assertContains(page, "Sign in to join")
        self.assertContains(page, "Ann invited you")
        client.force_login(self.bob)
        chat = client.get("/chat/")
        self.assertContains(chat, "Ann invited you to share lists and the pantry")
        self.post(client, "household_join_accept", code=house.invite_code)
        self.assertNotContains(client.get("/chat/"), "invited you to share lists")

    def test_reset_link_stops_the_old_one(self):
        house = self.household()
        old = house.invite_code
        response = self.post(self.client_for(self.ann), "household_reset_link")
        self.assertNotIn(old, response.json()["join_link"])
        self.assertEqual(self.client_for(self.bob).get(reverse("household_join", kwargs={"code": old})).status_code, 404)

    def test_pages_render(self):
        self.household(self.bob)
        self.assertContains(self.client_for(self.ann).get(reverse("household")), 'id="invite-link"')
        bob_page = self.client_for(self.bob).get(reverse("household"))
        self.assertContains(bob_page, "Leave household")
        self.assertNotContains(bob_page, 'id="invite-link"')
        self.assertContains(self.client_for(self.cat).get(reverse("household")), "Start household")


class LiveSyncTests(HouseholdTestCase):
    def test_version_moves_on_every_shared_change(self):
        house = self.household(self.bob)
        ann, bob = self.client_for(self.ann), self.client_for(self.bob)
        steps = [
            lambda: self.post(ann, "shopping_create_list", {"name": "Shop"}),
            lambda: self.post(bob, "shopping_add_items", {"items": ["Milk"]}, list_id=ShoppingList.objects.get().pk),
            lambda: self.post(bob, "shopping_update_item", {"checked": True}, item_id=ShoppingItem.objects.get().pk),
            lambda: self.post(ann, "pantry_add", {"items": ["Bread"]}),
            lambda: self.post(ann, "pantry_delete", item_id=PantryItem.objects.get(name="Bread").pk),
            lambda: self.post(ann, "shopping_update_list", {"shared": False}, list_id=ShoppingList.objects.get().pk),
        ]
        for step in steps:
            before = self.version(house)
            self.assertEqual(step().status_code, 200)
            self.assertGreater(self.version(house), before)

        synced = bob.get(reverse("shopping_sync")).json()["household"]
        self.assertEqual(synced["version"], self.version(house))
        self.assertEqual([m["name"] for m in synced["members"]], ["Ann", "Bob"])

    def test_private_changes_do_not_wake_the_household(self):
        house = self.household(self.bob)
        own = ShoppingList.objects.create(user=self.bob, name="Private")
        before = self.version(house)
        self.post(self.client_for(self.bob), "shopping_add_items", {"items": ["Gift"]}, list_id=own.pk)
        self.assertEqual(self.version(house), before)

    def test_sync_without_a_household(self):
        self.assertIsNone(self.client_for(self.cat).get(reverse("shopping_sync")).json()["household"])


class ReminderTests(HouseholdTestCase):
    def test_everyone_in_the_household_is_reminded_once(self):
        from authentication.notify import send_expiry_reminders
        house = self.household(self.bob)
        PantryItem.objects.create(user=self.ann, household=house, name="Milk", expires_on=timezone.localdate())
        self.assertIsNotNone(send_expiry_reminders(self.bob))
        self.assertIsNone(send_expiry_reminders(self.ann))   # already told with Bob's reminder
        self.assertEqual(set(Notification.objects.filter(type="expiring").values_list("user__email", flat=True)),
                         {"ann@example.com", "bob@example.com"})
