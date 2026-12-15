from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from ai_recipe_app.utils import purge_expired_chats


class Command(BaseCommand):
    help = "Delete chats older than each user's history retention setting (run daily via cron)."

    def handle(self, *args, **options):
        total = 0
        for user in get_user_model().objects.filter(history_retention_days__gt=0):
            total += len(purge_expired_chats(user))
        self.stdout.write(self.style.SUCCESS(f"Deleted {total} expired chat(s)."))
