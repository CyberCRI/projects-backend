from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from apps.accounts.factories import UserFactory
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import ProjectFactory


@override_settings(API_KEY="test-api-key", API_KEY_HEADER_NAME="X-API-Key")
class ProjectsByUserEmailsTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        organization = OrganizationFactory()
        cls.single_owner = UserFactory(email="Single.Owner@Example.org")
        cls.multi_owner = UserFactory(email="multi@example.org")
        cls.member_only = UserFactory(email="member@example.org")
        cls.no_project = UserFactory(email="nothing@example.org")

        cls.project = ProjectFactory(organizations=[organization])
        cls.project.owners.add(cls.single_owner)
        cls.project.members.add(cls.member_only)

        for _ in range(2):
            ProjectFactory(organizations=[organization]).owners.add(cls.multi_owner)

        deleted = ProjectFactory(organizations=[organization])
        deleted.owners.add(cls.no_project)
        deleted.deleted_at = timezone.now()
        deleted.save()

        cls.url = reverse("Project-by_user_emails")

    def test_requires_api_key(self):
        response = self.client.post(self.url, {"emails": []}, format="json")
        self.assertIn(
            response.status_code,
            (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN),
        )

    def test_batch_lookup(self):
        response = self.client.post(
            self.url,
            {
                "emails": [
                    " single.owner@example.ORG ",
                    "multi@example.org",
                    "member@example.org",
                    "nothing@example.org",
                    "unknown@example.org",
                    "",
                    "not-an-email",
                ]
            },
            format="json",
            headers={"X-API-Key": "test-api-key"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.json()["results"]
        self.assertEqual(
            set(results),
            {
                "single.owner@example.org",
                "multi@example.org",
                "member@example.org",
                "nothing@example.org",
                "unknown@example.org",
                "not-an-email",
            },
        )
        self.project.refresh_from_db()
        self.assertEqual(
            results["single.owner@example.org"],
            [
                {
                    "id": self.project.id,
                    "slug": self.project.slug,
                    "title": self.project.title,
                    "life_status": self.project.life_status,
                    "created_at": self.project.created_at.isoformat(),
                    "updated_at": self.project.updated_at.isoformat(),
                }
            ],
        )
        self.assertEqual(len(results["multi@example.org"]), 2)
        self.assertEqual(results["member@example.org"], [])
        self.assertEqual(results["nothing@example.org"], [])
        self.assertEqual(results["unknown@example.org"], [])
