from django.core.management.base import BaseCommand

from apps.commons.encryption import generate_key


class Command(BaseCommand):
    help = "Generate a new AES-256 key for FIELD_ENCRYPTION_KEYS."

    def handle(self, *args, **options):
        self.stdout.write(generate_key())
