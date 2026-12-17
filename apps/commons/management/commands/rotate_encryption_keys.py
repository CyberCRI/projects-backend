from django.core.management.base import BaseCommand, CommandError

from apps.commons.encryption import (
    get_encrypted_fields,
    get_rows_to_rotate,
    rotate_encrypted_fields,
)


class Command(BaseCommand):
    help = (
        "Re-encrypt with the first key of FIELD_ENCRYPTION_KEYS the values "
        "encrypted with older keys. Run it after adding a new key in first "
        "position, before removing the old key. See apps/commons/encryption.py."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help=(
                "Only count the rows still encrypted with an older key, and fail if "
                "there are any. Nothing is changed."
            ),
        )

    def handle(self, *args, **options):
        if options["check"]:
            self.check_rotation()
        else:
            self.rotate()

    def rotate(self):
        for model, fields in get_encrypted_fields().items():
            count = rotate_encrypted_fields(model, fields)
            self.stdout.write(
                f"{model._meta.label}: {count} rows re-encrypted ({', '.join(fields)})"
            )
        self.stdout.write(self.style.SUCCESS("Done"))

    def check_rotation(self):
        total = 0
        for model, fields in get_encrypted_fields().items():
            count = get_rows_to_rotate(model, fields).count()
            total += count
            self.stdout.write(
                f"{model._meta.label}: {count} rows encrypted with an old key"
            )
        if total:
            raise CommandError(
                f"{total} rows are still encrypted with an old key: run "
                "rotate_encryption_keys before removing it."
            )
        self.stdout.write(
            self.style.SUCCESS("All values are encrypted with the first key")
        )
