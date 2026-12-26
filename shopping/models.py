import secrets

from django.conf import settings
from django.db import models


def _invite_code() -> str:
    return secrets.token_urlsafe(9)


class Household(models.Model):
    """People who share shopping lists and one pantry (Pro). The owner's plan keeps sharing on."""

    name       = models.CharField(max_length=60)
    owner      = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="owned_households")
    invite_code = models.CharField(max_length=20, unique=True, default=_invite_code)
    version    = models.PositiveBigIntegerField(default=0)   # bumped on every shared change; clients poll it
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class HouseholdMember(models.Model):
    household = models.ForeignKey(Household, on_delete=models.CASCADE, related_name="members")
    user      = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="household_membership")
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["joined_at", "id"]

    def __str__(self):
        return f"{self.user} in {self.household}"


class ShoppingList(models.Model):
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shopping_lists")
    # Set = shared with everyone in that household; the creator (`user`) can make it private again
    household  = models.ForeignKey(Household, on_delete=models.SET_NULL, null=True, blank=True, related_name="lists")
    name       = models.CharField(max_length=100)
    group_by_aisle = models.BooleanField(default=False)
    add_to_pantry  = models.BooleanField(default=True)   # ticking an item adds it to the pantry
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.name} ({self.user.email})"

    def to_dict(self, viewer=None):
        items = sorted(self.items.all(), key=lambda i: (i.checked, i.position, i.id))
        shared = self.household_id is not None
        return {
            "id":         self.id,
            "name":       self.name,
            "group_by_aisle": self.group_by_aisle,
            "add_to_pantry": self.add_to_pantry,
            "updated_at": self.updated_at.isoformat(),
            "shared":     shared,
            "mine":       viewer is None or self.user_id == viewer.pk,
            "owner_name": first_name(self.user) if shared else "",
            "items":      [item.to_dict(with_author=shared) for item in items],
        }


class ShoppingItem(models.Model):
    shopping_list = models.ForeignKey(ShoppingList, on_delete=models.CASCADE, related_name="items")
    text          = models.CharField(max_length=300)
    checked       = models.BooleanField(default=False)
    aisle         = models.CharField(max_length=20, blank=True)   # "" = not sorted yet (see shopping/aisles.py)
    position      = models.PositiveIntegerField(default=0)
    added_by      = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["checked", "position", "id"]

    def __str__(self):
        return self.text

    def to_dict(self, with_author=False):
        data = {"id": self.id, "text": self.text, "checked": self.checked, "aisle": self.aisle}
        if with_author and self.added_by_id:
            data["by"] = first_name(self.added_by)
        return data


class PantryItem(models.Model):
    """Something the user has at home. The amount is kept apart from the name: "500 g" + "chicken thighs"."""

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pantry_items")   # who added it
    # Set = part of that household's shared pantry (then `user` is just who added it)
    # (a deleted household hands each item back to whoever added it)
    household  = models.ForeignKey(Household, on_delete=models.SET_NULL, null=True, blank=True, related_name="pantry_items")
    name       = models.CharField(max_length=120)
    quantity   = models.CharField(max_length=40, blank=True)   # free text: "500 g", "6", "1 bunch"
    aisle      = models.CharField(max_length=20, blank=True)
    # Set when ticking a shopping item added this, so unticking it can take it back out
    from_shopping_item = models.ForeignKey(ShoppingItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    expires_on = models.DateField(null=True, blank=True)
    expiry_estimated   = models.BooleanField(default=False)          # our shelf-life guess, not the user's date
    expiry_notified_on = models.DateField(null=True, blank=True)     # last use-it-up reminder for this date
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["user", "name"]), models.Index(fields=["household", "name"])]

    def __str__(self):
        return f"{self.name} ({self.user.email})"

    def to_dict(self):
        return {"id": self.id, "name": self.name, "quantity": self.quantity, "aisle": self.aisle,
                "expires_on": self.expires_on.isoformat() if self.expires_on else None,
                "expiry_estimated": self.expiry_estimated}


def first_name(user) -> str:
    """How someone is shown to the rest of their household: first name, else the part of the email before @."""
    if user is None:
        return ""
    return (user.name or "").strip().split(" ")[0] or user.email.split("@")[0]
