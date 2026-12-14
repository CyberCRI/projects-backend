from unittest.mock import Mock, patch

from faker import Faker

from apps.accounts.factories import PeopleGroupFactory, SeedUserFactory
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from services.keycloak.interface import KeycloakService

faker = Faker()


class PeopleGroupKeycloakGroupTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()

    @patch.object(KeycloakService, "service")
    def test_no_keycloak_calls_without_code(self, mocked_service):
        people_group = PeopleGroupFactory(organization=self.organization)
        keycloak_account = Mock()
        self.assertIsNone(KeycloakService.get_people_group_group(people_group))
        self.assertIsNone(
            KeycloakService.get_or_create_people_group_group(people_group)
        )
        KeycloakService.add_user_to_people_group_group(keycloak_account, people_group)
        KeycloakService.remove_user_from_people_group_group(
            keycloak_account, people_group
        )
        mocked_service.assert_not_called()

    def test_get_or_create_creates_missing_parents(self):
        # New organization: its keycloak group does not exist yet
        organization = OrganizationFactory()
        people_group = PeopleGroupFactory(
            organization=organization, keycloak_code=faker.slug()
        )
        group = KeycloakService.get_or_create_people_group_group(people_group)
        self.assertEqual(
            group["path"],
            f"/organizations/{organization.code}/{people_group.keycloak_code}",
        )
        self.assertIsNotNone(KeycloakService.get_organization_group(organization))
        self.assertEqual(
            KeycloakService.get_or_create_people_group_group(people_group)["id"],
            group["id"],
        )

    def test_add_and_remove_user(self):
        people_group = PeopleGroupFactory(
            organization=self.organization, keycloak_code=faker.slug()
        )
        user = SeedUserFactory()

        # Removing from a group that does not exist does not create it
        KeycloakService.remove_user_from_people_group_group(
            user.keycloak_account, people_group
        )
        self.assertIsNone(KeycloakService.get_people_group_group(people_group))

        KeycloakService.add_user_to_people_group_group(
            user.keycloak_account, people_group
        )
        infos = KeycloakService.sanitize_group_keycloak(user.keycloak_account)
        self.assertEqual(list(infos.people_groups), [people_group])

        KeycloakService.remove_user_from_people_group_group(
            user.keycloak_account, people_group
        )
        infos = KeycloakService.sanitize_group_keycloak(user.keycloak_account)
        self.assertFalse(infos.people_groups.exists())
