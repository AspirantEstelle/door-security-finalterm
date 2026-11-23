from django.core.management.base import BaseCommand

from events.storage import purge_expired


class Command(BaseCommand):
    help = "Delete expired private event media and metadata, retaining only delivery keys."

    def handle(self, *args, **options):
        self.stdout.write(f"Removed {purge_expired()} expired event(s).")
