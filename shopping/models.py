from django.conf import settings
from django.db import models


class ShoppingList(models.Model):
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shopping_lists")
    name       = models.CharField(max_length=100)
    group_by_aisle = models.BooleanField(default=False)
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
