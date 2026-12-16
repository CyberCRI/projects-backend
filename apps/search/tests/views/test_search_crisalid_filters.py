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
from services.crisalid.factories import (
    ResearcherFactory,
    ResearcherStructureFactory,
    StructureFactory,
)
from services.crisalid.models import ResearcherStructure, Structure

PROJECT = SearchObject.SearchObjectType.PROJECT
PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
USER = SearchObject.SearchObjectType.USER


class SearchCrisalidFiltersTestCase(JwtAPITestCase, SearchTestCaseMixin):
    """
    Researcher filters only apply to users, structure filters only to groups:
    the other types pass through.
    """

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

        def user():
            return UserFactory(
                publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
                groups=[cls.organization.get_users()],
            )

        def group():
            return PeopleGroupFactory(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC,
                organization=cls.organization,
            )

        researcher_user = user()
        lab_group = group()
        cls.lab = StructureFactory(
            organization=cls.organization,
            people_group=lab_group,
            generic_type=Structure.GenericType.UNIT,
        )
        ResearcherStructureFactory(
            researcher=ResearcherFactory(user=researcher_user),
            structure=cls.lab,
            position_code=ResearcherStructure.PositionCode.PR,
        )

        cls.so = {
            "project": SearchObject.objects.create(
                type=PROJECT,
                project=ProjectFactory(
                    publication_status=Project.PublicationStatus.PUBLIC,
                    organizations=[cls.organization],
                ),
            ),
            "researcher": SearchObject.objects.create(type=USER, user=researcher_user),
            "user": SearchObject.objects.create(type=USER, user=user()),
            "lab": SearchObject.objects.create(
                type=PEOPLE_GROUP, people_group=lab_group
            ),
            "group": SearchObject.objects.create(
                type=PEOPLE_GROUP, people_group=group()
            ),
        }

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

    @parameterized.expand(
        [
            # researcher filters: projects and groups are unaffected
            ({"is_researcher": "true"}, {"project", "researcher", "lab", "group"}),
            ({"is_researcher": "false"}, {"project", "user", "lab", "group"}),
            ({"position_code": "PR"}, {"project", "researcher", "lab", "group"}),
            ({"position_code": "MCF"}, {"project", "lab", "group"}),
            ({"research_structures": "LAB"}, {"project", "researcher", "lab", "group"}),
            # structure filters: projects and users are unaffected
            ({"is_structure": "true"}, {"project", "researcher", "user", "lab"}),
            ({"is_structure": "false"}, {"project", "researcher", "user", "group"}),
            (
                {"structure_generic_type": "unit"},
                {"project", "researcher", "user", "lab"},
            ),
            ({"structure_generic_type": "team"}, {"project", "researcher", "user"}),
            # both
            (
                {"is_researcher": "true", "is_structure": "true"},
                {"project", "researcher", "lab"},
            ),
            ({"is_researcher": "true", "types": "user"}, {"researcher"}),
        ]
    )
    def test_filter(self, params, expected):
        params = {
            key: value.replace("LAB", str(self.lab.id))
            for key, value in params.items()
        }
        self.assertSetEqual(self.list_keys(**params), expected)
