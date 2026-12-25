from django.apps import AppConfig


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "billing"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from .referrals import claim

        # Any sign-in (email code, Google, Apple) can complete a referral
        user_logged_in.connect(lambda sender, request, user, **kw: claim(request, user),
                               dispatch_uid="billing.referral_claim", weak=False)
