from django.urls import reverse
from rest_framework import status

from apps.accounts.factories import (
    PeopleGroupFactory,
    PeopleGroupLocationFactory,
    UserFactory,
)
from apps.accounts.models import PeopleGroup, PrivacySettings
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import LocationFactory, ProjectFactory
from apps.projects.models import Project
from apps.search.models import SearchObject
from apps.search.testcases import SearchTestCaseMixin

PROJECT = SearchObject.SearchObjectType.PROJECT
PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
USER = SearchObject.SearchObjectType.USER

PARIS = (48.8566, 2.3522)
PARIS_NEARBY = (48.8049, 2.1204)  # Versailles, ~18 km from Paris
LYON = (45.7640, 4.8357)  # ~390 km from Paris
NEW_YORK = (40.7128, -74.0060)


def near(point: tuple[float, float]) -> str:
    return f"{point[0]},{point[1]}"


class SearchGeoFilterTestCase(JwtAPITestCase, SearchTestCaseMixin):
    """
    `near=<lat>,<lng>` + `radius=<km>`: projects and groups with a location in
    the circle, users unaffected.

    Tested on the list endpoint (no OpenSearch involved).
    """

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

        def project(*points):
            item = ProjectFactory(
                publication_status=Project.PublicationStatus.PUBLIC,
                organizations=[cls.organization],
            )
            for lat, lng in points:
                LocationFactory(project=item, lat=lat, lng=lng)
            return item

        def group(*points):
            item = PeopleGroupFactory(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC,
                organization=cls.organization,
            )
            for lat, lng in points:
                PeopleGroupLocationFactory(people_group=item, lat=lat, lng=lng)
            return item

        items = {
            "paris_project": project(PARIS),
            "paris_group": group(PARIS),
            "lyon_project": project(LYON),
            "lyon_group": group(LYON),
            "nearby_project": project(PARIS_NEARBY),
            # two locations, only one in Paris: returned once
            "multi_project": project(NEW_YORK, PARIS),
            "no_location_project": project(),
            "no_location_group": group(),
            "user": UserFactory(
                publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
                groups=[cls.organization.get_users()],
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
        cls.all_keys = set(cls.so)

    def get(self, **params):
        return self.client.get(
            reverse("Search-list", args=(self.organization.code,)), params
        )

    def list_keys(self, **params) -> list[str]:
        response = self.get(**params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {obj.id: key for key, obj in self.so.items()}
        return [
            ids_to_key[result["id"]]
            for result in response.json()["results"]
            if result["id"] in ids_to_key
        ]

    def test_no_geo_filter(self):
        self.assertSetEqual(set(self.list_keys()), self.all_keys)

    def test_radius_without_near_is_ignored(self):
        self.assertSetEqual(set(self.list_keys(radius=1)), self.all_keys)

    def test_near_with_radius(self):
        keys = self.list_keys(near=near(PARIS), radius=10)
        self.assertCountEqual(
            keys, ["paris_project", "paris_group", "multi_project", "user"]
        )

    def test_near_default_radius(self):
        # default 10 km: Versailles (~18 km) is out
        self.assertSetEqual(
            set(self.list_keys(near=near(PARIS))),
            {"paris_project", "paris_group", "multi_project", "user"},
        )

    def test_near_larger_radius(self):
        self.assertSetEqual(
            set(self.list_keys(near=near(PARIS), radius=30)),
            {"paris_project", "paris_group", "nearby_project", "multi_project", "user"},
        )
        self.assertSetEqual(
            set(self.list_keys(near=near(PARIS), radius=500)),
            {
                "paris_project",
                "paris_group",
                "nearby_project",
                "multi_project",
                "lyon_project",
                "lyon_group",
                "user",
            },
        )

    def test_near_decimal_radius(self):
        self.assertSetEqual(
            set(self.list_keys(near=near(PARIS), radius=0.5)),
            {"paris_project", "paris_group", "multi_project", "user"},
        )

    def test_near_with_types(self):
        self.assertSetEqual(
            set(self.list_keys(near=near(LYON), radius=10, types="project")),
            {"lyon_project"},
        )
        self.assertSetEqual(
            set(self.list_keys(near=near(LYON), radius=10, types="user")),
            {"user"},
        )

    def test_invalid_near(self):
        for value in ["abc", "48.85", "48.85,2.35,1", "95,2", "45,190"]:
            with self.subTest(near=value):
                response = self.get(near=value)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_radius(self):
        for value in ["0", "-5", "abc"]:
            with self.subTest(radius=value):
                response = self.get(near=near(PARIS), radius=value)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
