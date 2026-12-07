from typing import TypedDict

from django.contrib.contenttypes.models import ContentType
from keycloak.exceptions import KeycloakError

from apps.accounts.models import PeopleGroup, ProjectUser
from apps.organizations.models import Organization
from projects.celery import app
from services.keycloak.interface import KeycloakService
from services.keycloak.models import KeycloakAccount

KEYCLOAK_RETRY_OPTIONS = {
    "autoretry_for": (KeycloakError,),
    "retry_backoff": True,
    "max_retries": 5,
}


class KeycloakGroupCandidates(TypedDict, total=False):
    """Ids of the organizations and people groups to sync in keycloak."""

    organizations: list[int]
    people_groups: list[int]


def should_be_in_keycloak_organization(
    user: ProjectUser, organization: Organization
) -> bool:
    """A user is synced in an organization keycloak group if they have any role in
    the organization."""
    return user.groups.filter(
        data__content_type=ContentType.objects.get_for_model(Organization),
        organizations=organization,
    ).exists()


def should_be_in_keycloak_people_group(
    user: ProjectUser, people_group: PeopleGroup
) -> bool:
    """
    A user is synced in a people group keycloak group if they have any role in
    the people group. Organization roles are not checked here: keycloak holds
    the information, and applications pulling it check the organization.
    """
    return user.groups.filter(
        data__content_type=ContentType.objects.get_for_model(PeopleGroup),
        people_groups=people_group,
    ).exists()


@app.task(
    name="services.keycloak.tasks.sync_user_keycloak_groups",
    **KEYCLOAK_RETRY_OPTIONS,
)
def sync_user_keycloak_groups(
    user_id: int,
    added: KeycloakGroupCandidates,
    removed: KeycloakGroupCandidates,
):
    _sync_user_keycloak_groups(user_id, added, removed)


def _sync_user_keycloak_groups(
    user_id: int,
    added: KeycloakGroupCandidates,
    removed: KeycloakGroupCandidates,
):
    """
    Sync the keycloak groups of a user for the given candidate organizations and
    people groups.

    The decision is made on the current state, not on the event that triggered
    the sync:
        - an added candidate is added to keycloak only if the user should be in it
        - a removed candidate is removed from keycloak only if the user should not
          be in it anymore (e.g. a role change is a remove + add, and must not
          remove the user from keycloak)
    Users are never removed from keycloak groups they were not removed from in
    Projects: they might have been added by another application.
    """
    user = (
        ProjectUser.objects.filter(id=user_id)
        .select_related("keycloak_account")
        .first()
    )
    if not user or not hasattr(user, "keycloak_account"):
        return
    keycloak_account = user.keycloak_account

    added_ids = set(added.get("organizations", []))
    removed_ids = set(removed.get("organizations", []))
    for organization in Organization.objects.filter(id__in=added_ids | removed_ids):
        if should_be_in_keycloak_organization(user, organization):
            if organization.id in added_ids:
                KeycloakService.add_user_to_organization_group(
                    keycloak_account, organization
                )
        elif organization.id in removed_ids:
            KeycloakService.remove_user_from_organization_group(
                keycloak_account, organization
            )

    added_ids = set(added.get("people_groups", []))
    removed_ids = set(removed.get("people_groups", []))
    people_groups = PeopleGroup.objects.filter(
        id__in=added_ids | removed_ids
    ).select_related("organization")
    for people_group in people_groups:
        if should_be_in_keycloak_people_group(user, people_group):
            if people_group.id in added_ids:
                KeycloakService.add_user_to_people_group_group(
                    keycloak_account, people_group
                )
        elif people_group.id in removed_ids:
            KeycloakService.remove_user_from_people_group_group(
                keycloak_account, people_group
            )


@app.task(
    name="services.keycloak.tasks.sync_people_group_keycloak_members",
    **KEYCLOAK_RETRY_OPTIONS,
)
def sync_people_group_keycloak_members(people_group_id: int):
    _sync_people_group_keycloak_members(people_group_id)


def _sync_people_group_keycloak_members(people_group_id: int):
    """
    Add all members of a people group to its keycloak group. Nobody is removed.
    """
    people_group = (
        PeopleGroup.objects.filter(id=people_group_id)
        .select_related("organization")
        .first()
    )
    if people_group:
        keycloak_accounts = KeycloakAccount.objects.filter(
            user__groups__data__content_type=ContentType.objects.get_for_model(
                PeopleGroup
            ),
            user__groups__people_groups=people_group,
        ).distinct()
        KeycloakService.add_users_to_people_group_group(keycloak_accounts, people_group)


def sync_organization_keycloak_members(organization_id: int):
    """
    Add all users with a role in an organization to its keycloak group. Nobody
    is removed.
    """
    organization = Organization.objects.filter(id=organization_id).first()
    if organization:
        keycloak_accounts = KeycloakAccount.objects.filter(
            user__groups__data__content_type=ContentType.objects.get_for_model(
                Organization
            ),
            user__groups__organizations=organization,
        ).distinct()
        KeycloakService.add_users_to_organization_group(keycloak_accounts, organization)
