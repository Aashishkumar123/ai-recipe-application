from django.core.management.base import BaseCommand

from ui.extract import collect
from ui.i18n import CODES, catalog


class Command(BaseCommand):
    help = "List interface strings missing a translation (ui/locale/<code>.json)."

    def handle(self, *args, **options):
        keys = collect()
        self.stdout.write(f"{len(keys)} strings")
        for code in CODES:
            if code == "en":
                continue
            missing = sorted(k for k in keys if not catalog(code).get(k))
            self.stdout.write(f"{code}: {len(missing)} missing")
            for k in missing:
                self.stdout.write(f"  {k}")
