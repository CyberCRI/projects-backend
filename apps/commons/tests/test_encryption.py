import base64
from io import StringIO
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.db import connection, models
from django.test import TestCase, override_settings
from django.test.utils import isolate_apps

from apps.commons.encryption import (
    DecryptionError,
    EncryptedTextField,
    decrypt,
    encrypt,
    generate_key,
    get_current_prefix,
    rotate_encrypted_fields,
)

OLD_KEY = generate_key()
NEW_KEY = generate_key()


class EncryptionTestCase(TestCase):
    def test_encrypt_decrypt(self):
        token = encrypt("secret")
        self.assertTrue(token.startswith(get_current_prefix()))
        self.assertNotIn("secret", token)
        self.assertNotEqual(token, encrypt("secret"))  # Random nonce
        self.assertEqual(decrypt(token), "secret")

    def test_field_conversion(self):
        field = EncryptedTextField()
        token = field.get_prep_value("secret")
        self.assertNotEqual(token, "secret")
        self.assertEqual(field.from_db_value(token, None, connection), "secret")
        for empty in ["", None]:
            self.assertEqual(field.get_prep_value(empty), empty)
            self.assertEqual(field.from_db_value(empty, None, connection), empty)

    def test_tampered_value(self):
        version, key_id, payload = encrypt("secret").split(":")
        data = bytearray(base64.urlsafe_b64decode(payload))
        data[-1] ^= 1
        tampered = base64.urlsafe_b64encode(bytes(data)).decode()
        for token in [
            f"{version}:{key_id}:{tampered}",
            f"v2:{key_id}:{payload}",
            "not-encrypted",
        ]:
            with self.subTest(token=token), self.assertRaises(DecryptionError):
                decrypt(token)

    def test_invalid_keys(self):
        short_key = base64.urlsafe_b64encode(b"0" * 16).decode()
        for keys in [[], ["not base64 !"], [short_key]]:
            with (
                self.subTest(keys=keys),
                override_settings(FIELD_ENCRYPTION_KEYS=keys),
                self.assertRaises(ImproperlyConfigured),
            ):
                encrypt("secret")

    def test_unknown_key(self):
        with override_settings(FIELD_ENCRYPTION_KEYS=[OLD_KEY]):
            token = encrypt("secret")
        with (
            override_settings(FIELD_ENCRYPTION_KEYS=[NEW_KEY]),
            self.assertRaises(DecryptionError),
        ):
            decrypt(token)

    def test_old_keys_decrypt_first_key_encrypts(self):
        with override_settings(FIELD_ENCRYPTION_KEYS=[OLD_KEY]):
            old_token = encrypt("secret")
        with override_settings(FIELD_ENCRYPTION_KEYS=[NEW_KEY, OLD_KEY]):
            self.assertEqual(decrypt(old_token), "secret")
            new_token = encrypt("secret")
        with override_settings(FIELD_ENCRYPTION_KEYS=[NEW_KEY]):
            self.assertEqual(decrypt(new_token), "secret")

    def test_generate_encryption_key(self):
        stdout = StringIO()
        call_command("generate_encryption_key", stdout=stdout)
        key = stdout.getvalue().strip()
        self.assertEqual(len(base64.urlsafe_b64decode(key)), 32)
        with override_settings(FIELD_ENCRYPTION_KEYS=[key]):
            self.assertEqual(decrypt(encrypt("secret")), "secret")


@isolate_apps("apps.commons")
class RotateEncryptedFieldsTestCase(TestCase):
    def test_rotate_encrypted_fields(self):
        class Secret(models.Model):
            value = EncryptedTextField(blank=True)

            class Meta:
                app_label = "commons"

        with connection.schema_editor() as schema_editor:
            schema_editor.create_model(Secret)

        with override_settings(FIELD_ENCRYPTION_KEYS=[OLD_KEY]):
            secrets = [Secret.objects.create(value=f"secret-{i}") for i in range(3)]
            Secret.objects.create(value="")

        with (
            override_settings(FIELD_ENCRYPTION_KEYS=[NEW_KEY, OLD_KEY]),
            patch(
                "apps.commons.management.commands.rotate_encryption_keys"
                ".get_encrypted_fields",
                return_value={Secret: ["value"]},
            ),
        ):
            # Values still encrypted with the old key
            with self.assertRaisesMessage(CommandError, "3 rows"):
                call_command("rotate_encryption_keys", "--check", stdout=StringIO())
            # Empty value skipped
            self.assertEqual(
                rotate_encrypted_fields(Secret, ["value"], batch_size=2), 3
            )
            # Already encrypted with the first key: nothing to do
            self.assertEqual(rotate_encrypted_fields(Secret, ["value"]), 0)
            call_command("rotate_encryption_keys", "--check", stdout=StringIO())

        # Old key removed: values are still readable
        with override_settings(FIELD_ENCRYPTION_KEYS=[NEW_KEY]):
            for i, secret in enumerate(secrets):
                self.assertEqual(Secret.objects.get(pk=secret.pk).value, f"secret-{i}")
            self.assertTrue(Secret.objects.filter(value="").exists())
