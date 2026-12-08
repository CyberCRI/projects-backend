from unittest.mock import patch

from django.urls import reverse
from parameterized import parameterized
from rest_framework import status

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.accounts.models import PeopleGroup, PrivacySettings
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import ProjectFactory
from apps.projects.models import Project
from apps.search.models import SearchObject
from apps.search.testcases import SearchTestCaseMixin

PROJECT = SearchObject.SearchObjectType.PROJECT
PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
USER = SearchObject.SearchObjectType.USER


class SearchTypeFiltersTestCase(JwtAPITestCase, SearchTestCaseMixin):
    """
    Filters that only apply to some types: the other types pass through.

    Tested on the list endpoint (no OpenSearch involved) so the result is the
    filtered queryset itself.
    """

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

        def project(key: str, life_status: str, language: str) -> Project:
            return ProjectFactory(
                title=key,
                life_status=life_status,
                language=language,
                publication_status=Project.PublicationStatus.PUBLIC,
                organizations=[cls.organization],
            )

        def user(language: str):
            return UserFactory(
                language=language,
                publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
                groups=[cls.organization.get_users()],
            )

        items = {
            "project_running_en": project(
                "project_running_en", Project.LifeStatus.RUNNING, "en"
            ),
            "project_completed_fr": project(
                "project_completed_fr", Project.LifeStatus.COMPLETED, "fr"
            ),
            "project_canceled_en": project(
                "project_canceled_en", Project.LifeStatus.CANCELED, "en"
            ),
            "user_en": user("en"),
            "user_fr": user("fr"),
            "group": PeopleGroupFactory(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC,
                organization=cls.organization,
            ),
        }
        cls.so = {}
        for key, item in items.items():
            if isinstance(item, Project):
                cls.so[key] = SearchObject.objects.create(type=PROJECT, project=item)
            elif isinstance(item, PeopleGroup):
                cls.so[key] = SearchObject.objects.create(
                    type=PEOPLE_GROUP, people_group=item
                )
            else:
                cls.so[key] = SearchObject.objects.create(type=USER, user=item)

    def list_keys(self, **params) -> set[str]:
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)), params
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {obj.id: key for key, obj in self.so.items()}
        return {ids_to_key[result["id"]] for result in response.json()["results"]}

    @parameterized.expand(
        [
            ("completed", {"project_completed_fr"}),
            ("running,canceled", {"project_running_en", "project_canceled_en"}),
            ("toreview", set()),
        ]
    )
    def test_filter_by_life_status(self, life_status, expected_projects):
        # users and groups are not affected by the filter
        self.assertSetEqual(
            self.list_keys(life_status=life_status),
            expected_projects | {"user_en", "user_fr", "group"},
        )

    def test_filter_by_life_status_projects_only(self):
        self.assertSetEqual(
            self.list_keys(life_status="completed", types="project"),
            {"project_completed_fr"},
        )

    @parameterized.expand(
        [
            ("en", {"project_running_en", "project_canceled_en", "user_en"}),
            ("fr", {"project_completed_fr", "user_fr"}),
            (
                "en,fr",
                {
                    "project_running_en",
                    "project_canceled_en",
                    "project_completed_fr",
                    "user_en",
                    "user_fr",
                },
            ),
        ]
    )
    def test_filter_by_language(self, languages, expected):
        # projects and users are filtered, groups are not affected
        self.assertSetEqual(self.list_keys(languages=languages), expected | {"group"})

    def test_filter_users_by_language(self):
        self.assertSetEqual(self.list_keys(languages="fr", types="user"), {"user_fr"})

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_search_sends_filtered_ids_to_opensearch(self, mocked_search):
        mocked_search.return_value = self.opensearch_search_objects_mocked_return(
            search_objects=[], query="search"
        )
        response = self.client.get(
            reverse("Search-search", args=(self.organization.code, "search")),
            {"languages": "fr", "life_status": "completed"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertSetEqual(
            set(mocked_search.call_args.kwargs["search_object_id"]),
            {
                self.so["project_completed_fr"].id,
                self.so["user_fr"].id,
                self.so["group"].id,
            },
        )
