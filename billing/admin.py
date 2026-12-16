from django.contrib import admin

from .models import DailyUsage, Subscription


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display    = ("user", "plan", "interval", "status", "comp_plan", "current_period_end", "cancel_at_period_end")
    list_filter     = ("plan", "status", "comp_plan")
    search_fields   = ("user__email", "stripe_customer_id", "stripe_subscription_id")
    readonly_fields = ("plan", "interval", "status", "current_period_end", "cancel_at_period_end",
                       "stripe_customer_id", "stripe_subscription_id", "updated_at")


@admin.register(DailyUsage)
class DailyUsageAdmin(admin.ModelAdmin):
    list_display  = ("user", "date", "recipes")
    search_fields = ("user__email",)
