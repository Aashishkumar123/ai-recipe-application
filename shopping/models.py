from django.conf import settings
from django.db import models


class ShoppingList(models.Model):
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shopping_lists")
    name       = models.CharField(max_length=100)
    group_by_aisle = models.BooleanField(default=False)
    add_to_pantry  = models.BooleanField(default=True)   # ticking an item adds it to the pantry
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.name} ({self.user.email})"

    def to_dict(self):
        items = sorted(self.items.all(), key=lambda i: (i.checked, i.position, i.id))
        return {
            "id":         self.id,
            "name":       self.name,
            "group_by_aisle": self.group_by_aisle,
            "add_to_pantry": self.add_to_pantry,
            "updated_at": self.updated_at.isoformat(),
            "items":      [item.to_dict() for item in items],
        }


class ShoppingItem(models.Model):
    shopping_list = models.ForeignKey(ShoppingList, on_delete=models.CASCADE, related_name="items")
    text          = models.CharField(max_length=300)
    checked       = models.BooleanField(default=False)
    aisle         = models.CharField(max_length=20, blank=True)   # "" = not sorted yet (see shopping/aisles.py)
    position      = models.PositiveIntegerField(default=0)
    created_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["checked", "position", "id"]

    def __str__(self):
        return self.text

    def to_dict(self):
        return {"id": self.id, "text": self.text, "checked": self.checked, "aisle": self.aisle}


class PantryItem(models.Model):
    """Something the user has at home. Names carry no quantity ("chicken thighs", not "500 g chicken thighs")."""

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pantry_items")
    name       = models.CharField(max_length=120)
    aisle      = models.CharField(max_length=20, blank=True)
    # Set when ticking a shopping item added this, so unticking it can take it back out
    from_shopping_item = models.ForeignKey(ShoppingItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["user", "name"])]

    def __str__(self):
        return f"{self.name} ({self.user.email})"

    def to_dict(self):
        return {"id": self.id, "name": self.name, "aisle": self.aisle}
