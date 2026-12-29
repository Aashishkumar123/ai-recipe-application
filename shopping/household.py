"""Household sharing (Pro): shopping lists and one pantry shared between up to MAX_MEMBERS people.

Rules
- Someone on Pro creates a household and shares its join link; members don't need Pro themselves.
- The pantry is shared: joining merges your pantry into the household's.
- Lists are shared one by one. New lists start shared; lists you had before joining stay private
  until you share them. Only the person who made a list can delete it or make it private.
- Leaving: your lists come back to you as private; the pantry stays with the household.
  If the owner leaves, the longest-standing member takes over.
- Sharing pauses (members fall back to their own private things) while the owner isn't on Pro;
  the owner still sees everything, and it all comes back when they're on Pro again.
- Every shared change bumps Household.version; the sidebar polls /lists/api/sync/ for it.
"""
from django.db import transaction
from django.db.models import F, Q
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Household, HouseholdMember, PantryItem, ShoppingItem, ShoppingList, first_name
from .pantry import MAX_QUANTITY, add_quantities
from ui.i18n import gettext as _t

MAX_MEMBERS = 6
MAX_NAME = 60


class HouseholdError(Exception):
    pass


# ── Who sees what ─────────────────────────────────────────────

def household_of(user) -> Household | None:
    """The household this user belongs to, shared or paused."""
    if not getattr(user, "is_authenticated", False):
        return None
    membership = HouseholdMember.objects.select_related("household__owner").filter(user=user).first()
    return membership.household if membership else None


def sharing_on(household: Household) -> bool:
    from billing.plans import can
    return can(household.owner, "household")


def active_household(user) -> Household | None:
    """The household whose shared lists and pantry this user sees right now."""
    household = household_of(user)
    if household and (household.owner_id == user.pk or sharing_on(household)):
        return household
    return None


def lists_for(user):
    """Lists this user can open: their own (shared or not) and everything shared with their household."""
    household = active_household(user)
    scope = Q(user=user)
    if household:
        scope |= Q(household=household)
    return ShoppingList.objects.filter(scope)


def pantry_for(user):
    household = active_household(user)
    if household:
        return PantryItem.objects.filter(household=household)
    return PantryItem.objects.filter(user=user, household__isnull=True)


def summary(user, household: Household | None = None) -> dict | None:
    """For the sidebar: name, members, version, and whether sharing is paused."""
    household = household or household_of(user)
    if not household:
        return None
    members = [m.user for m in household.members.select_related("user")]
    return {
        "id": household.id,
        "name": household.name,
        "version": household.version,
        "paused": not sharing_on(household),
        "is_owner": household.owner_id == user.pk,
        "owner_name": first_name(household.owner),
        "members": [{"name": first_name(u), "initial": (first_name(u)[:1] or "?").upper(), "me": u.pk == user.pk}
                    for u in members],
    }


# ── Live updates ──────────────────────────────────────────────

def bump(household_id) -> None:
    if household_id:
        Household.objects.filter(pk=household_id).update(version=F("version") + 1)


@receiver([post_save, post_delete], sender=ShoppingList)
def _list_changed(sender, instance, **kwargs):
    bump(instance.household_id)
    # Made private (or moved): the household it left needs to drop it too
    previous = getattr(instance, "_previous_household_id", None)
    if previous and previous != instance.household_id:
        bump(previous)


@receiver([post_save, post_delete], sender=ShoppingItem)
def _item_changed(sender, instance, **kwargs):
    household_id = ShoppingList.objects.filter(pk=instance.shopping_list_id).values_list("household_id", flat=True).first()
    bump(household_id)


@receiver([post_save, post_delete], sender=PantryItem)
def _pantry_changed(sender, instance, **kwargs):
    bump(instance.household_id)


# ── Creating, joining, leaving ────────────────────────────────

def clean_name(value) -> str:
    return " ".join(str(value or "").split())[:MAX_NAME]


def default_name(user) -> str:
    return f"{first_name(user)}'s household"


@transaction.atomic
def create(user, name: str = "") -> Household:
    from billing.plans import can
    if household_of(user):
        raise HouseholdError("You're already in a household. Leave it first to start a new one.")
    if not can(user, "household"):
        raise HouseholdError("Household sharing is part of Pro.")
    household = Household.objects.create(name=clean_name(name) or default_name(user), owner=user)
    _add_member(household, user)
    return household


def household_for_code(code: str) -> Household | None:
    return Household.objects.select_related("owner").filter(invite_code=(code or "").strip()).first()


@transaction.atomic
def join(user, household: Household) -> None:
    current = household_of(user)
    if current and current.pk == household.pk:
        return
    if current:
        raise HouseholdError(_t("You're already in “{name}”. Leave it first to join another household.", name=current.name))
    household = Household.objects.select_for_update().get(pk=household.pk)
    if household.members.count() >= MAX_MEMBERS:
        raise HouseholdError(_t("This household is full ({n} people).", n=MAX_MEMBERS))
    _add_member(household, user)


def _add_member(household: Household, user) -> None:
    HouseholdMember.objects.create(household=household, user=user)
    _merge_pantry(user, household)
    bump(household.pk)


def _merge_pantry(user, household: Household) -> None:
    """Move the user's own pantry into the household's, adding up amounts of things both have."""
    shared = {p.name.lower(): p for p in PantryItem.objects.filter(household=household)}
    for item in PantryItem.objects.filter(user=user, household__isnull=True):
        match = shared.get(item.name.lower())
        if not match:
            item.household = household
            item.save(update_fields=["household"])
            shared[item.name.lower()] = item
            continue
        if item.quantity:
            total = (add_quantities(match.quantity, item.quantity) or f"{match.quantity} + {item.quantity}") if match.quantity else item.quantity
            match.quantity = total[:MAX_QUANTITY]
        if item.expires_on and (not match.expires_on or item.expires_on < match.expires_on):
            match.expires_on, match.expiry_estimated = item.expires_on, item.expiry_estimated   # the sooner date wins
        match.save(update_fields=["quantity", "expires_on", "expiry_estimated"])
        item.delete()


@transaction.atomic
def leave(user) -> None:
    """Take `user` out of their household (see the rules at the top)."""
    membership = HouseholdMember.objects.select_related("household").filter(user=user).first()
    if not membership:
        return
    household = Household.objects.select_for_update().get(pk=membership.household_id)
    membership.delete()
    for shopping_list in ShoppingList.objects.filter(household=household, user=user):
        shopping_list._previous_household_id = household.pk
        shopping_list.household = None
        shopping_list.save(update_fields=["household"])
    successor = household.members.select_related("user").first()
    if successor is None:
        household.delete()   # last one out: the pantry goes back to whoever added each item
        return
    if household.owner_id == user.pk:
        household.owner = successor.user
        household.save(update_fields=["owner"])
    # The pantry stays; items this person added now belong to the household's owner
    PantryItem.objects.filter(household=household, user=user).update(user=household.owner)
    bump(household.pk)


def remove(owner, member_user) -> None:
    household = household_of(owner)
    if not household or household.owner_id != owner.pk:
        raise HouseholdError("Only the household's owner can remove people.")
    if member_user.pk == owner.pk:
        raise HouseholdError("Use “Leave household” to leave it yourself.")
    if household_of(member_user) != household:
        raise HouseholdError("They're not in your household.")
    leave(member_user)


@transaction.atomic
def dissolve(owner) -> None:
    """Owner ends the household: lists go back to whoever made them, pantry items to whoever added them."""
    household = household_of(owner)
    if not household or household.owner_id != owner.pk:
        raise HouseholdError("Only the household's owner can delete it.")
    # Owner keeps the shared pantry (they're usually the one who set it up)
    PantryItem.objects.filter(household=household).update(user=owner)
    household.delete()


def rename(owner, name: str) -> Household:
    household = household_of(owner)
    if not household or household.owner_id != owner.pk:
        raise HouseholdError("Only the household's owner can rename it.")
    name = clean_name(name)
    if not name:
        raise HouseholdError("Give it a name.")
    household.name = name
    household.save(update_fields=["name"])
    bump(household.pk)
    return household


def reset_link(owner) -> Household:
    from .models import _invite_code
    household = household_of(owner)
    if not household or household.owner_id != owner.pk:
        raise HouseholdError("Only the household's owner can reset the link.")
    household.invite_code = _invite_code()
    household.save(update_fields=["invite_code"])
    return household


def set_list_shared(user, shopping_list: ShoppingList, shared: bool) -> None:
    if shopping_list.user_id != user.pk:
        raise HouseholdError(_t("Only {name} can change who sees this list.", name=first_name(shopping_list.user)))
    household = active_household(user) if shared else None
    if shared and not household:
        raise HouseholdError("Join or start a household to share lists.")
    shopping_list._previous_household_id = shopping_list.household_id
    shopping_list.household = household
    shopping_list.save(update_fields=["household", "updated_at"])
