from unittest.mock import patch

from django.urls import reverse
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


class SearchInMyGroupsTestCase(JwtAPITestCase, SearchTestCaseMixin):
    """
    `in_my_groups`: groups of the user, their other members and their projects.

    Tested on the list endpoint (no OpenSearch involved) so the result is the
    filtered queryset itself.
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

        def group(**kwargs):
            return PeopleGroupFactory(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC,
                organization=cls.organization,
                **kwargs,
            )

        def project():
            return ProjectFactory(
                publication_status=Project.PublicationStatus.PUBLIC,
                organizations=[cls.organization],
            )

        cls.me = user()
        items = {
            "me": cls.me,
            "teammate": user(),
            "leader": user(),
            "stranger": user(),
            "root_mate": user(),
            "my_group": group(),
            "other_group": group(),
            "team_project": project(),
            "featured_project": project(),
            "other_group_project": project(),
            "other_project": project(),
        }
        cls.items = items
        my_group, other_group = items["my_group"], items["other_group"]
        # memberships
        my_group.get_members().users.add(cls.me, items["teammate"])
        my_group.get_leaders().users.add(items["leader"])
        other_group.get_members().users.add(items["stranger"])
        # the root group (everyone is in it) never counts as one of my groups
        root_group = PeopleGroup.update_or_create_root(cls.organization)
        root_group.get_members().users.add(cls.me, items["root_mate"])
        # projects: my group in the team, featured by my group, other group's
        items["team_project"].get_member_groups().people_groups.add(my_group)
        my_group.featured_projects.add(items["featured_project"])
        items["other_group_project"].get_member_groups().people_groups.add(
            other_group
        )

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
        cls.in_my_groups = {
            "my_group",
            "teammate",
            "leader",
            "team_project",
            "featured_project",
        }

    def list_keys(self, **params) -> set[str]:
        response = self.client.get(
            reverse("Search-list", args=(self.organization.code,)), params
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {obj.id: key for key, obj in self.so.items()}
        return {ids_to_key[result["id"]] for result in response.json()["results"]}

    def test_in_my_groups(self):
        self.client.force_authenticate(self.me)
        self.assertSetEqual(self.list_keys(in_my_groups="true"), self.in_my_groups)

    def test_in_my_groups_false_or_absent(self):
        self.client.force_authenticate(self.me)
        self.assertSetEqual(self.list_keys(in_my_groups="false"), self.all_keys)
        self.assertSetEqual(self.list_keys(), self.all_keys)

    def test_in_my_groups_anonymous_is_ignored(self):
        self.assertSetEqual(self.list_keys(in_my_groups="true"), self.all_keys)

    def test_in_my_groups_with_types(self):
        self.client.force_authenticate(self.me)
        self.assertSetEqual(
            self.list_keys(in_my_groups="true", types="user"),
            {"teammate", "leader"},
        )
        self.assertSetEqual(
            self.list_keys(in_my_groups="true", types="project"),
            {"team_project", "featured_project"},
        )

    def test_in_my_groups_user_without_groups(self):
        self.client.force_authenticate(self.items["root_mate"])
        self.assertSetEqual(self.list_keys(in_my_groups="true"), set())

    @patch("apps.search.interface.OpenSearchService.multi_match_prefix_search")
    def test_search_sends_filtered_ids_to_opensearch(self, mocked_search):
        mocked_search.return_value = self.opensearch_search_objects_mocked_return(
            search_objects=[], query="search"
        )
        self.client.force_authenticate(self.me)
        response = self.client.get(
            reverse("Search-search", args=(self.organization.code, "search")),
            {"in_my_groups": "true"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertSetEqual(
            set(mocked_search.call_args.kwargs["search_object_id"]),
            {self.so[key].id for key in self.in_my_groups},
        )
