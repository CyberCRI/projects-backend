from django.db import connection
from django.test import TestCase

from apps.commons.encryption import get_current_prefix, get_encrypted_fields
from services.moodle.admin import MoodleIntegrationForm
from services.moodle.factories import MoodleIntegrationFactory
from services.moodle.models import MoodleIntegration


class MoodleIntegrationTokenTestCase(TestCase):
    def test_token_encrypted_in_database(self):
        integration = MoodleIntegrationFactory(token="secret-token")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT token FROM moodle_moodleintegration WHERE id = %s",
                [integration.id],
            )
            raw_token = cursor.fetchone()[0]
        self.assertTrue(raw_token.startswith(get_current_prefix()))
        self.assertNotIn("secret-token", raw_token)
        self.assertEqual(
            MoodleIntegration.objects.get(id=integration.id).token, "secret-token"
        )

    def test_token_is_rotated(self):
        self.assertEqual(get_encrypted_fields()[MoodleIntegration], ["token"])


class MoodleIntegrationFormTestCase(TestCase):
    def _data(self, **kwargs):
        return {
            "name": "Moodle",
            "base_url": "https://moodle.example.com",
            "auth_method": "oauth2",
            "enabled": True,
            **kwargs,
        }

    def test_token_required_on_creation(self):
        form = MoodleIntegrationForm(data=self._data(token=""))
        self.assertFalse(form.is_valid())
        self.assertIn("token", form.errors)

    def test_token_kept_if_empty(self):
        integration = MoodleIntegrationFactory(token="secret-token")
        form = MoodleIntegrationForm(data=self._data(token=""), instance=integration)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        integration.refresh_from_db()
        self.assertEqual(integration.token, "secret-token")

    def test_token_changed(self):
        integration = MoodleIntegrationFactory(token="secret-token")
        form = MoodleIntegrationForm(
            data=self._data(token="new-token"), instance=integration
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        integration.refresh_from_db()
        self.assertEqual(integration.token, "new-token")

    def test_token_never_displayed(self):
        integration = MoodleIntegrationFactory(token="secret-token")
        self.assertNotIn(
            "secret-token", MoodleIntegrationForm(instance=integration).as_p()
        )
