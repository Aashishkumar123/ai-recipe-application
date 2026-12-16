from django.conf import settings
from django.db import models

PLAN_CHOICES = [("free", "Free"), ("plus", "Plus"), ("pro", "Pro")]


class Subscription(models.Model):
    """A user's plan, kept in sync with Stripe by the webhook (billing.services.sync_subscription)."""

    user     = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscription")
    plan     = models.CharField(max_length=10, choices=PLAN_CHOICES, default="free")
    interval = models.CharField(max_length=10, blank=True)            # "month" / "year"
    status   = models.CharField(max_length=30, blank=True)            # Stripe subscription status
    current_period_end   = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    stripe_customer_id     = models.CharField(max_length=255, blank=True, db_index=True)
    stripe_subscription_id = models.CharField(max_length=255, blank=True, db_index=True)
    # Granted by an admin without payment (friends, testing); wins over the Stripe plan
    comp_plan  = models.CharField(max_length=10, choices=PLAN_CHOICES, blank=True,
                                  help_text="Give this plan for free (overrides Stripe).")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.email}: {self.comp_plan or self.plan} ({self.status or 'no subscription'})"


class DailyUsage(models.Model):
    """Recipe requests per user per day. A counter (not a count of messages) so deleting chats can't reset it."""

    user    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="daily_usage")
    date    = models.DateField()
    recipes = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "date"], name="unique_usage_per_day")]
