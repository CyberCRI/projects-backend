from io import StringIO
from unittest.mock import call, patch

from django.core.management import call_command
from faker import Faker
from keycloak import KeycloakAdmin

from apps.accounts.factories import PeopleGroupFactory, SeedUserFactory, UserFactory
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.projects.factories import ProjectFactory
from services.keycloak.interface import KeycloakService
from services.keycloak.tasks import (
    _sync_people_group_keycloak_members,
    _sync_user_keycloak_groups,
)

faker = Faker()


@patch("services.keycloak.signals.sync_people_group_keycloak_members.delay")
@patch("services.keycloak.signals.sync_user_keycloak_groups.delay")
class KeycloakSyncSignalsTestCase(JwtAPITestCase):
    """Which sync tasks are triggered by which changes. Keycloak is not called."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.people_group = PeopleGroupFactory(
            organization=cls.organization, keycloak_code=faker.slug()
        )
        cls.other_people_group = PeopleGroupFactory(organization=cls.organization)

    def test_add_to_people_group(self, mocked_user_sync, mocked_members_sync):
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(self.people_group.get_members())
        mocked_user_sync.assert_called_once_with(
            user.id, {"people_groups": [self.people_group.id]}, {}
        )

    def test_remove_from_people_group(self, mocked_user_sync, mocked_members_sync):
        user = UserFactory(groups=[self.people_group.get_members()])
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.remove(self.people_group.get_members())
        mocked_user_sync.assert_called_once_with(
            user.id, {}, {"people_groups": [self.people_group.id]}
        )

    def test_clear_groups(self, mocked_user_sync, mocked_members_sync):
        user = UserFactory(
            groups=[self.organization.get_users(), self.people_group.get_members()]
        )
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.clear()
        mocked_user_sync.assert_called_once_with(
            user.id,
            {},
            {
                "organizations": [self.organization.id],
                "people_groups": [self.people_group.id],
            },
        )

    def test_reverse_add(self, mocked_user_sync, mocked_members_sync):
        users = UserFactory.create_batch(2)
        with self.captureOnCommitCallbacks(execute=True):
            self.people_group.get_members().users.add(*users)
        mocked_user_sync.assert_has_calls(
            [
                call(user.id, {"people_groups": [self.people_group.id]}, {})
                for user in users
            ],
            any_order=True,
        )

    def test_organization_roles(self, mocked_user_sync, mocked_members_sync):
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(self.organization.get_viewers())
        mocked_user_sync.assert_called_once_with(
            user.id, {"organizations": [self.organization.id]}, {}
        )
        mocked_user_sync.reset_mock()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.remove(self.organization.get_viewers())
        mocked_user_sync.assert_called_once_with(
            user.id, {}, {"organizations": [self.organization.id]}
        )

    def test_no_sync_for_other_groups(self, mocked_user_sync, mocked_members_sync):
        # People group without keycloak_code
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(self.other_people_group.get_members())
            user.groups.remove(self.other_people_group.get_members())
        mocked_user_sync.assert_not_called()

    def test_no_sync_for_project_groups_linked_to_people_group(
        self, mocked_user_sync, mocked_members_sync
    ):
        # A people group member of a project is linked to the project role groups
        project = ProjectFactory(organizations=[self.organization])
        self.people_group.groups.add(project.get_members())
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(project.get_members())
        mocked_user_sync.assert_not_called()

    def test_keycloak_code_change(self, mocked_user_sync, mocked_members_sync):
        people_group = PeopleGroupFactory(organization=self.organization)
        # Unrelated save: no sync
        with self.captureOnCommitCallbacks(execute=True):
            people_group.description = faker.text()
            people_group.save()
        mocked_members_sync.assert_not_called()
        # Code set or changed: sync
        for code in [faker.slug(), faker.slug()]:
            with self.captureOnCommitCallbacks(execute=True):
                people_group.keycloak_code = code
                people_group.save()
            mocked_members_sync.assert_called_once_with(people_group.id)
            mocked_members_sync.reset_mock()
        # Code removed: no sync
        with self.captureOnCommitCallbacks(execute=True):
            people_group.keycloak_code = ""
            people_group.save()
        mocked_members_sync.assert_not_called()


class KeycloakSyncTasksTestCase(JwtAPITestCase):
    """Keycloak decisions made by the sync tasks, against the real keycloak."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()

    def setUp(self):
        super().setUp()
        self.people_group = PeopleGroupFactory(
            organization=self.organization, keycloak_code=faker.slug()
        )

    def _keycloak_infos(self, user):
        return KeycloakService.sanitize_group_keycloak(user.keycloak_account)

    def _is_in_keycloak_people_group(self, user) -> bool:
        infos = self._keycloak_infos(user)
        return infos.people_groups.filter(id=self.people_group.id).exists()

    def _is_in_keycloak_organization(self, user) -> bool:
        infos = self._keycloak_infos(user)
        return infos.organizations.filter(id=self.organization.id).exists()

    def _sync_people_group(self, user, added=False, removed=False):
        candidates = {"people_groups": [self.people_group.id]}
        _sync_user_keycloak_groups(
            user.id, candidates if added else {}, candidates if removed else {}
        )

    def _sync_organization(self, user, added=False, removed=False):
        candidates = {"organizations": [self.organization.id]}
        _sync_user_keycloak_groups(
            user.id, candidates if added else {}, candidates if removed else {}
        )

    # Organizations

    def test_add_organization_member(self):
        user = SeedUserFactory(groups=[self.organization.get_facilitators()])
        self._sync_organization(user, added=True)
        self.assertTrue(self._is_in_keycloak_organization(user))

    def test_remove_former_organization_member(self):
        user = SeedUserFactory()
        KeycloakService.add_user_to_organization_group(
            user.keycloak_account, self.organization
        )
        self._sync_organization(user, removed=True)
        self.assertFalse(self._is_in_keycloak_organization(user))

    def test_organization_role_change_does_not_remove(self):
        user = SeedUserFactory(groups=[self.organization.get_admins()])
        KeycloakService.add_user_to_organization_group(
            user.keycloak_account, self.organization
        )
        self._sync_organization(user, removed=True)
        self.assertTrue(self._is_in_keycloak_organization(user))

    def test_not_organization_member_not_removed_without_removal(self):
        # Added to the keycloak group by another application: kept on add events
        user = SeedUserFactory()
        KeycloakService.add_user_to_organization_group(
            user.keycloak_account, self.organization
        )
        self._sync_organization(user, added=True)
        self.assertTrue(self._is_in_keycloak_organization(user))

    # People groups

    def test_add_people_group_member(self):
        user = SeedUserFactory(groups=[self.people_group.get_members()])
        self._sync_people_group(user, added=True)
        self.assertTrue(self._is_in_keycloak_people_group(user))

    def test_remove_former_people_group_member(self):
        user = SeedUserFactory(groups=[self.organization.get_users()])
        KeycloakService.add_user_to_people_group_group(
            user.keycloak_account, self.people_group
        )
        self._sync_people_group(user, removed=True)
        self.assertFalse(self._is_in_keycloak_people_group(user))

    def test_people_group_role_change_does_not_remove(self):
        # A role change is a remove + add: the user is still a member
        user = SeedUserFactory(groups=[self.people_group.get_leaders()])
        KeycloakService.add_user_to_people_group_group(
            user.keycloak_account, self.people_group
        )
        self._sync_people_group(user, added=True, removed=True)
        self.assertTrue(self._is_in_keycloak_people_group(user))

    def test_not_people_group_member_not_removed_without_removal(self):
        # Added to the keycloak group by another application: kept on add events
        user = SeedUserFactory(groups=[self.organization.get_users()])
        KeycloakService.add_user_to_people_group_group(
            user.keycloak_account, self.people_group
        )
        self._sync_people_group(user, added=True)
        self.assertTrue(self._is_in_keycloak_people_group(user))

    def test_project_role_is_not_people_group_membership(self):
        project = ProjectFactory(organizations=[self.organization])
        self.people_group.groups.add(project.get_members())
        user = SeedUserFactory(groups=[project.get_members()])
        self._sync_people_group(user, added=True)
        self.assertFalse(self._is_in_keycloak_people_group(user))
        _sync_people_group_keycloak_members(self.people_group.id)
        self.assertFalse(self._is_in_keycloak_people_group(user))

    def test_sync_people_group_members(self):
        member = SeedUserFactory(
            groups=[self.organization.get_users(), self.people_group.get_managers()]
        )
        not_in_organization = SeedUserFactory(groups=[self.people_group.get_members()])
        not_member = SeedUserFactory(groups=[self.organization.get_users()])
        _sync_people_group_keycloak_members(self.people_group.id)
        self.assertTrue(self._is_in_keycloak_people_group(member))
        self.assertTrue(self._is_in_keycloak_people_group(not_in_organization))
        self.assertFalse(self._is_in_keycloak_people_group(not_member))


class StoreGroupsInKeycloakCommandTestCase(JwtAPITestCase):
    def test_store_groups_in_kc(self):
        organization = OrganizationFactory()
        people_group = PeopleGroupFactory(
            organization=organization, keycloak_code=faker.slug()
        )
        already_synced = SeedUserFactory(groups=[organization.get_users()])
        KeycloakService.add_user_to_organization_group(
            already_synced.keycloak_account, organization
        )
        organization_member = SeedUserFactory(groups=[organization.get_admins()])
        people_group_member = SeedUserFactory(groups=[people_group.get_members()])

        original_group_user_add = KeycloakAdmin.group_user_add
        with patch.object(
            KeycloakAdmin,
            "group_user_add",
            autospec=True,
            side_effect=original_group_user_add,
        ) as mocked_group_user_add:
            call_command("store_groups_in_kc", stdout=StringIO())

        # Only missing memberships are added
        added_user_ids = {
            str(kwargs["user_id"]) for _, kwargs in mocked_group_user_add.call_args_list
        }
        self.assertEqual(
            added_user_ids,
            {
                str(organization_member.keycloak_account.keycloak_id),
                str(people_group_member.keycloak_account.keycloak_id),
            },
        )
        for user in [already_synced, organization_member]:
            infos = KeycloakService.sanitize_group_keycloak(user.keycloak_account)
            self.assertIn(organization, infos.organizations)
        infos = KeycloakService.sanitize_group_keycloak(
            people_group_member.keycloak_account
        )
        self.assertIn(people_group, infos.people_groups)
