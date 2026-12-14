from unittest.mock import Mock, patch

from django.test import TestCase

from apps.accounts.factories import PeopleGroupFactory
from apps.organizations.factories import OrganizationFactory
from services.keycloak.interface import KeycloakService


class ParseOrganizationGroupPathTestCase(TestCase):
    def test_parse_organization_group_path(self):
        cases = [
            ("/organizations/ORG", ("ORG", None)),
            ("/organizations/ORG/group", ("ORG", "group")),
            ("/organizations/ORG/group/deeper", (None, None)),
            ("/organizations", (None, None)),
            ("/organizations/", (None, None)),
            ("/projects/administrators", (None, None)),
            ("/other/ORG", (None, None)),
            ("", (None, None)),
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                self.assertEqual(
                    KeycloakService.parse_organization_group_path(path), expected
                )


class SanitizeGroupKeycloakTestCase(TestCase):
    @patch.object(KeycloakService, "get_user_groups")
    def test_sanitize_group_keycloak(self, mocked_get_user_groups):
        organization = OrganizationFactory()
        other_organization = OrganizationFactory()
        # An organization whose code collides with a people group code
        colliding_organization = OrganizationFactory()
        people_group = PeopleGroupFactory(
            organization=organization, keycloak_code=colliding_organization.code
        )
        # Same keycloak_code in another organization: must not match
        PeopleGroupFactory(
            organization=other_organization,
            keycloak_code=colliding_organization.code,
        )
        # No keycloak_code: never matches
        PeopleGroupFactory(organization=organization)
        mocked_get_user_groups.return_value = [
            {
                "name": organization.code,
                "path": f"/organizations/{organization.code}",
            },
            {
                "name": colliding_organization.code,
                "path": f"/organizations/{organization.code}/{colliding_organization.code}",
            },
            {"name": "unknown", "path": f"/organizations/{organization.code}/unknown"},
            {"name": "administrators", "path": "/projects/administrators"},
        ]
        infos = KeycloakService.sanitize_group_keycloak(Mock())
        self.assertTrue(infos.is_administrator)
        self.assertEqual(list(infos.organizations), [organization])
        self.assertEqual(list(infos.people_groups), [people_group])

    @patch.object(KeycloakService, "get_user_groups")
    def test_sanitize_group_keycloak_no_people_groups(self, mocked_get_user_groups):
        PeopleGroupFactory(organization=OrganizationFactory())
        mocked_get_user_groups.return_value = []
        infos = KeycloakService.sanitize_group_keycloak(Mock())
        self.assertFalse(infos.organizations.exists())
        self.assertFalse(infos.people_groups.exists())
