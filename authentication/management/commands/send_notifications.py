from django.contrib.auth import get_user_model
from django.db.models import Q
from django.core.management.base import BaseCommand
from django.utils import timezone

from authentication.models import Announcement
from authentication.notify import (
    due, send_announcement, send_expiry_reminders, send_recipe_suggestions, send_weekly_digest, send_weekly_tip,
)

# kind → (opt-in field, last-sent field, sender)
KINDS = {
    "digest":      ("notif_weekly_digest",      "digest_sent_at",      send_weekly_digest),
    "suggestions": ("notif_recipe_suggestions", "suggestions_sent_at", send_recipe_suggestions),
    "tips":        ("notif_tips_updates",       "tip_sent_at",         send_weekly_tip),
}


class Command(BaseCommand):
    help = ("Send due notifications: weekly digest (Sundays), recipe suggestions and a cooking tip (weekly), "
            "use-it-up reminders (daily), plus unsent announcements. Run daily from cron; it never sends the same kind twice in a week.")

    def add_arguments(self, parser):
        parser.add_argument("--kind", choices=[*KINDS, "expiring", "announcements", "all"], default="all")
        parser.add_argument("--user", help="Only this email address (handy for testing)")
        parser.add_argument("--force", action="store_true", help="Ignore the weekly schedule and Sunday-only digest")

    def handle(self, *args, kind="all", user=None, force=False, **options):
        now = timezone.now()
        users = get_user_model().objects.filter(is_active=True)
        if user:
            users = users.filter(email__iexact=user)

        for name, (opt_in, sent_field, sender) in KINDS.items():
            if kind not in (name, "all"):
                continue
            if name == "digest" and not force and timezone.localdate().weekday() != 6:
                self.stdout.write("digest: not Sunday, skipped")
                continue
            sent = skipped = 0
            for u in users.filter(**{opt_in: True}):
                if not force and not due(u, sent_field, now):
                    continue
                if sender(u):
                    sent += 1
                else:
                    skipped += 1   # nothing to say (e.g. no activity) — try again next run
                    continue
                setattr(u, sent_field, now)
                u.save(update_fields=[sent_field])
            self.stdout.write(f"{name}: sent {sent}, nothing to send for {skipped}")

        # Use-it-up reminders run every day; each item is only reminded about once per use-by date
        if kind in ("expiring", "all"):
            sent = sum(1 for u in users.filter(Q(pantry_items__expires_on__isnull=False)
                                                  | Q(household_membership__household__pantry_items__expires_on__isnull=False),
                                                  notif_expiry_reminders=True).distinct()
                       if send_expiry_reminders(u))
            self.stdout.write(f"expiring: sent {sent}")

        if kind in ("announcements", "all"):
            for announcement in Announcement.objects.filter(sent_at__isnull=True):
                count = send_announcement(announcement, users.filter(notif_tips_updates=True))
                self.stdout.write(f"announcement {announcement.title!r}: sent to {count}")

        self.stdout.write(self.style.SUCCESS("Done."))
