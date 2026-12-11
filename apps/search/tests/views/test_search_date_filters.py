from datetime import datetime

from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.accounts.models import PeopleGroup, PrivacySettings, ProjectUser
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import ProjectFactory
from apps.projects.models import Project
from apps.search.models import SearchObject
from apps.search.testcases import SearchTestCaseMixin

PROJECT = SearchObject.SearchObjectType.PROJECT
PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
USER = SearchObject.SearchObjectType.USER


def dt(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return timezone.make_aware(datetime(year, month, day, hour))


class SearchDateFiltersTestCase(JwtAPITestCase, SearchTestCaseMixin):
    """
    `created_after` / `created_before` (item `created_at`) and
    `last_update_after` / `last_update_before` (`SearchObject.last_update`).

    Tested on the list endpoint (no OpenSearch involved).
    """

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        project = ProjectFactory(
            publication_status=Project.PublicationStatus.PUBLIC,
            organizations=[cls.organization],
        )
        group = PeopleGroupFactory(
            publication_status=PeopleGroup.PublicationStatus.PUBLIC,
            organization=cls.organization,
        )
        user = UserFactory(
            publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
            groups=[cls.organization.get_users()],
        )
        never_logged = UserFactory(
            publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
            groups=[cls.organization.get_users()],
        )
        # created_at is auto_now_add: set it with update()
        Project.objects.filter(pk=project.pk).update(created_at=dt(2024, 1, 10))
        PeopleGroup.objects.filter(pk=group.pk).update(created_at=dt(2024, 3, 10))
        ProjectUser.objects.filter(pk=user.pk).update(created_at=dt(2024, 5, 10))
        ProjectUser.objects.filter(pk=never_logged.pk).update(
            created_at=dt(2024, 7, 10)
        )

        cls.so = {
            "project": SearchObject.objects.create(
                type=PROJECT, project=project, last_update=dt(2025, 1, 10)
            ),
            "group": SearchObject.objects.create(
                type=PEOPLE_GROUP, people_group=group, last_update=dt(2025, 3, 10)
            ),
            "user": SearchObject.objects.create(
                type=USER, user=user, last_update=dt(2025, 5, 10)
            ),
            "never_logged": SearchObject.objects.create(
                type=USER, user=never_logged, last_update=None
            ),
        }
        cls.all_keys = set(cls.so)

    def list_keys(self, **params) -> set[str]:
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)), params
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {obj.id: key for key, obj in self.so.items()}
        return {
            ids_to_key[result["id"]]
            for result in response.json()["results"]
            if result["id"] in ids_to_key
        }

    def test_no_date_filter(self):
        self.assertSetEqual(self.list_keys(), self.all_keys)

    def test_created_after(self):
        self.assertSetEqual(
            self.list_keys(created_after="2024-03-01"),
            {"group", "user", "never_logged"},
        )

    def test_created_before(self):
        self.assertSetEqual(
            self.list_keys(created_before="2024-04-01"), {"project", "group"}
        )

    def test_created_range(self):
        self.assertSetEqual(
            self.list_keys(created_after="2024-02-01", created_before="2024-06-01"),
            {"group", "user"},
        )

    def test_created_bounds_are_inclusive(self):
        self.assertSetEqual(
            self.list_keys(created_after="2024-03-10", created_before="2024-03-10"),
            {"group"},
        )

    def test_last_update_after(self):
        self.assertSetEqual(
            self.list_keys(last_update_after="2025-03-01"), {"group", "user"}
        )

    def test_last_update_before(self):
        self.assertSetEqual(
            self.list_keys(last_update_before="2025-04-01"), {"project", "group"}
        )

    def test_last_update_range(self):
        self.assertSetEqual(
            self.list_keys(
                last_update_after="2025-02-01", last_update_before="2025-06-01"
            ),
            {"group", "user"},
        )

    def test_last_update_bounds_are_inclusive(self):
        self.assertSetEqual(
            self.list_keys(
                last_update_after="2025-05-10", last_update_before="2025-05-10"
            ),
            {"user"},
        )

    def test_date_filters_with_types(self):
        self.assertSetEqual(
            self.list_keys(created_after="2024-03-01", types="user"),
            {"user", "never_logged"},
        )
        self.assertSetEqual(
            self.list_keys(last_update_after="2024-01-01", types="user"), {"user"}
        )

    def test_invalid_date(self):
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)),
            {"created_after": "not-a-date"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
