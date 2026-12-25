from django.contrib import admin

from .models import DailyUsage, Referral, ReferralCode, Subscription


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display    = ("user", "plan", "interval", "status", "comp_plan", "reward_until", "current_period_end", "cancel_at_period_end")
    list_filter     = ("plan", "status", "comp_plan")
    search_fields   = ("user__email", "stripe_customer_id", "stripe_subscription_id")
    readonly_fields = ("plan", "interval", "status", "current_period_end", "cancel_at_period_end",
                       "stripe_customer_id", "stripe_subscription_id", "updated_at")


@admin.register(DailyUsage)
class DailyUsageAdmin(admin.ModelAdmin):
    list_display  = ("user", "date", "recipes")
    search_fields = ("user__email",)


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display  = ("referrer", "friend", "created_at", "qualified_at", "referrer_reward")
    list_filter   = ("referrer_reward",)
    search_fields = ("referrer__email", "friend__email")
    raw_id_fields = ("referrer", "friend")


@admin.register(ReferralCode)
class ReferralCodeAdmin(admin.ModelAdmin):
    list_display  = ("code", "user", "created_at")
    search_fields = ("code", "user__email")
    raw_id_fields = ("user",)
