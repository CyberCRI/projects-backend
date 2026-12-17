from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from parameterized import parameterized
from rest_framework import status

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.accounts.models import PeopleGroup, PrivacySettings, ProjectUser, UserScore
from apps.commons.test import JwtAPITestCase
from apps.feedbacks.factories import FollowFactory
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import ProjectFactory
from apps.projects.models import Project, ProjectScore
from apps.search.models import SearchObject
from apps.search.testcases import SearchTestCaseMixin
from services.mixpanel.factories import MixpanelEventFactory

PROJECT = SearchObject.SearchObjectType.PROJECT
PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
USER = SearchObject.SearchObjectType.USER


class SearchSortingTestCase(JwtAPITestCase, SearchTestCaseMixin):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        now = timezone.localtime(timezone.now())

        def days_ago(days: int):
            return now - timezone.timedelta(days=days)

        cls.project_old = ProjectFactory(
            title="Beta",
            publication_status=Project.PublicationStatus.PUBLIC,
            organizations=[cls.organization],
        )
        cls.project_new = ProjectFactory(
            title="alpha",
            publication_status=Project.PublicationStatus.PUBLIC,
            organizations=[cls.organization],
        )
        cls.group_old = PeopleGroupFactory(
            name="Delta",
            publication_status=PeopleGroup.PublicationStatus.PUBLIC,
            organization=cls.organization,
        )
        cls.group_new = PeopleGroupFactory(
            name="charlie",
            publication_status=PeopleGroup.PublicationStatus.PUBLIC,
            organization=cls.organization,
        )
        cls.user_old = UserFactory(
            given_name="x",
            family_name="Echo",
            publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
            groups=[cls.organization.get_users()],
            last_login=days_ago(2),
        )
        cls.user_new = UserFactory(
            given_name="y",
            family_name="foxtrot",
            publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
            groups=[cls.organization.get_users()],
            last_login=days_ago(7),
        )

        # views: project_old 3, project_new 1
        for _ in range(3):
            MixpanelEventFactory(project=cls.project_old, organization=cls.organization)
        MixpanelEventFactory(project=cls.project_new, organization=cls.organization)

        # follows: project_new 2, project_old 0
        for _ in range(2):
            FollowFactory(project=cls.project_new)

        # popularity: project_old 5, user_old 3, project_new 1, user_new 0.5
        for project, score in [(cls.project_old, 5), (cls.project_new, 1)]:
            ProjectScore.objects.update_or_create(
                project=project, defaults={"score": score}
            )
        for user, score in [(cls.user_old, 3), (cls.user_new, 0.5)]:
            UserScore.objects.update_or_create(user=user, defaults={"score": score})

        # set last so no signal overrides them
        # `auto_now` / `auto_now_add` fields can only be forced with `update()`
        Project.objects.filter(pk=cls.project_old.pk).update(
            created_at=days_ago(10), updated_at=days_ago(1)
        )
        Project.objects.filter(pk=cls.project_new.pk).update(
            created_at=days_ago(1), updated_at=days_ago(8)
        )
        PeopleGroup.objects.filter(pk=cls.group_old.pk).update(
            created_at=days_ago(9), updated_at=days_ago(3)
        )
        PeopleGroup.objects.filter(pk=cls.group_new.pk).update(
            created_at=days_ago(2), updated_at=days_ago(6)
        )
        ProjectUser.objects.filter(pk=cls.user_old.pk).update(created_at=days_ago(8))
        ProjectUser.objects.filter(pk=cls.user_new.pk).update(created_at=days_ago(3))

        cls.so = {
            "project_old": SearchObject.objects.create(
                type=PROJECT, project=cls.project_old, last_update=days_ago(1)
            ),
            "project_new": SearchObject.objects.create(
                type=PROJECT, project=cls.project_new, last_update=days_ago(8)
            ),
            "group_old": SearchObject.objects.create(
                type=PEOPLE_GROUP, people_group=cls.group_old, last_update=days_ago(3)
            ),
            "group_new": SearchObject.objects.create(
                type=PEOPLE_GROUP, people_group=cls.group_new, last_update=days_ago(6)
            ),
            "user_old": SearchObject.objects.create(
                type=USER, user=cls.user_old, last_update=days_ago(2)
            ),
            "user_new": SearchObject.objects.create(
                type=USER, user=cls.user_new, last_update=days_ago(7)
            ),
        }
        # order returned by (mocked) OpenSearch, i.e. relevance
        cls.relevance = [
            "user_new",
            "group_old",
            "project_old",
            "user_old",
            "group_new",
            "project_new",
        ]

    def mock_hits(self, mocked_search):
        mocked_search.return_value = self.opensearch_search_objects_mocked_return(
            search_objects=[self.so[key] for key in self.relevance],
            query="search",
        )

    def result_keys(self, content: list[dict[str, Any]]) -> list[str]:
        ids_to_key = {obj.id: key for key, obj in self.so.items()}
        return [ids_to_key[result["id"]] for result in content]

    def search(self, **params):
        return self.client.get(
            reverse("Search-search", args=(self.organization.code, "search")),
            params,
        )

    @parameterized.expand(
        [
            (
                "-created_at",
                [
                    "project_new",
                    "group_new",
                    "user_new",
                    "user_old",
                    "group_old",
                    "project_old",
                ],
            ),
            (
                "created_at",
                [
                    "project_old",
                    "group_old",
                    "user_old",
                    "user_new",
                    "group_new",
                    "project_new",
                ],
            ),
            (
                "-updated_at",
                [
                    "project_old",
                    "user_old",
                    "group_old",
                    "group_new",
                    "user_new",
                    "project_new",
                ],
            ),
            (
                "updated_at",
                [
                    "project_new",
                    "user_new",
                    "group_new",
                    "group_old",
                    "user_old",
                    "project_old",
                ],
            ),
            (
                "name",
                [
                    "project_new",
                    "project_old",
                    "group_new",
                    "group_old",
                    "user_old",
                    "user_new",
                ],
            ),
            (
                "-name",
                [
                    "user_new",
                    "user_old",
                    "group_old",
                    "group_new",
                    "project_old",
                    "project_new",
                ],
            ),
            # types without views / follows / score keep the relevance order, last
            (
                "-views",
                [
                    "project_old",
                    "project_new",
                    "user_new",
                    "group_old",
                    "user_old",
                    "group_new",
                ],
            ),
            (
                "views",
                [
                    "project_new",
                    "project_old",
                    "user_new",
                    "group_old",
                    "user_old",
                    "group_new",
                ],
            ),
            (
                "-follows",
                [
                    "project_new",
                    "project_old",
                    "user_new",
                    "group_old",
                    "user_old",
                    "group_new",
                ],
            ),
            (
                "follows",
                [
                    "project_old",
                    "project_new",
                    "user_new",
                    "group_old",
                    "user_old",
                    "group_new",
                ],
            ),
            (
                "-popularity",
                [
                    "project_old",
                    "user_old",
                    "project_new",
                    "user_new",
                    "group_old",
                    "group_new",
                ],
            ),
            (
                "popularity",
                [
                    "user_new",
                    "project_new",
                    "user_old",
                    "project_old",
                    "group_old",
                    "group_new",
                ],
            ),
        ]
    )
    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_sorted_search(self, sort_by, expected, mocked_search):
        self.mock_hits(mocked_search)
        response = self.search(sort_by=sort_by)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["count"], 6)
        self.assertListEqual(self.result_keys(response.json()["results"]), expected)
        kwargs = mocked_search.call_args.kwargs
        self.assertEqual(kwargs["offset"], 0)
        self.assertEqual(kwargs["limit"], settings.OPENSEARCH_SORTED_SEARCH_MAX_RESULTS)

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_relevance_is_default(self, mocked_search):
        self.mock_hits(mocked_search)
        for params in [{}, {"sort_by": "relevance"}]:
            response = self.search(**params)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json()["count"], 6)
            self.assertListEqual(
                self.result_keys(response.json()["results"]), self.relevance
            )

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_sorted_search_pagination(self, mocked_search):
        self.mock_hits(mocked_search)
        response = self.search(sort_by="-created_at", limit=2, offset=1)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()
        self.assertEqual(content["count"], 6)
        self.assertListEqual(
            self.result_keys(content["results"]), ["group_new", "user_new"]
        )

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_sorted_search_no_hits(self, mocked_search):
        mocked_search.return_value = self.opensearch_search_objects_mocked_return(
            search_objects=[], query="search"
        )
        response = self.search(sort_by="-views")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["count"], 0)
        self.assertListEqual(response.json()["results"], [])

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_invalid_sort_by(self, mocked_search):
        self.mock_hits(mocked_search)
        response = self.search(sort_by="unknown")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("sort_by", response.json()["errors"])
        mocked_search.assert_not_called()

    def test_list_sort_by(self):
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)),
            {"sort_by": "-views"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # no relevance without a search: ties are broken by `-last_update`
        self.assertListEqual(
            self.result_keys(response.json()["results"]),
            [
                "project_old",
                "project_new",
                "user_old",
                "group_old",
                "group_new",
                "user_new",
            ],
        )

    def test_list_ordering_still_works(self):
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)),
            {"ordering": "-last_update"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertListEqual(
            self.result_keys(response.json()["results"]),
            [
                "project_old",
                "user_old",
                "group_old",
                "group_new",
                "user_new",
                "project_new",
            ],
        )

    def test_list_invalid_sort_by(self):
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)),
            {"sort_by": "unknown"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
