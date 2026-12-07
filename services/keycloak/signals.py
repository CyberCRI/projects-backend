from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models.signals import m2m_changed, post_save, pre_save
from django.dispatch import receiver

from apps.accounts.models import PeopleGroup, ProjectUser
from apps.organizations.models import Organization

from .tasks import (
    KeycloakGroupCandidates,
    sync_people_group_keycloak_members,
    sync_user_keycloak_groups,
)


def get_keycloak_group_candidates(group_ids: list[int]) -> KeycloakGroupCandidates:
    """
    Organizations and people groups synced with keycloak whose role groups are
    among the given permission groups. Project role groups linked to people
    groups are ignored.
    Organization roles are not checked for people groups: users are pushed to
    keycloak people groups even without an organization role.
    """
    if not group_ids:
        return {}
    candidates: KeycloakGroupCandidates = {}
    organization_ids = list(
        Organization.objects.filter(
            groups__data__content_type=ContentType.objects.get_for_model(Organization),
            groups__id__in=group_ids,
        )
        .values_list("id", flat=True)
        .distinct()
    )
    if organization_ids:
        candidates["organizations"] = organization_ids
    people_group_ids = list(
        PeopleGroup.objects.exclude(keycloak_code="")
        .filter(
            organization__isnull=False,
            groups__data__content_type=ContentType.objects.get_for_model(PeopleGroup),
            groups__id__in=group_ids,
        )
        .values_list("id", flat=True)
        .distinct()
    )
    if people_group_ids:
        candidates["people_groups"] = people_group_ids
    return candidates


@receiver(m2m_changed, sender=ProjectUser.groups.through)
def sync_keycloak_groups_on_groups_change(
    sender, instance, action, reverse, pk_set, **kwargs
):
    """
    Sync keycloak organization and people groups when users are added to or
    removed from groups, from either side of the relation (user.groups or
    group.users).
    """
    if action not in ["post_add", "post_remove", "pre_clear"]:
        return
    if reverse:  # instance is a Group
        group_ids = [instance.pk]
        user_ids = (
            list(instance.users.values_list("id", flat=True))
            if action == "pre_clear"
            else list(pk_set or [])
        )
    else:  # instance is a ProjectUser
        user_ids = [instance.pk]
        group_ids = (
            list(instance.groups.values_list("id", flat=True))
            if action == "pre_clear"
            else list(pk_set or [])
        )
    candidates = get_keycloak_group_candidates(group_ids)
    if not user_ids or not candidates:
        return
    added = candidates if action == "post_add" else {}
    removed = candidates if action != "post_add" else {}

    def _sync():
        for user_id in user_ids:
            sync_user_keycloak_groups.delay(user_id, added, removed)

    transaction.on_commit(_sync)


@receiver(pre_save, sender=PeopleGroup)
def track_people_group_keycloak_changes(sender, instance, **kwargs):
    """
    Flag the people group if its keycloak group changed (keycloak_code or
    organization), so its members are pushed to the new keycloak group.
    Members are not removed from the previous keycloak group.
    """
    instance._keycloak_group_changed = False
    if not instance.keycloak_code or instance._state.adding:
        return
    previous = (
        sender.objects.filter(pk=instance.pk)
        .values("keycloak_code", "organization_id")
        .first()
    )
    instance._keycloak_group_changed = previous != {
        "keycloak_code": instance.keycloak_code,
        "organization_id": instance.organization_id,
    }


@receiver(post_save, sender=PeopleGroup)
def sync_people_group_keycloak_members_on_change(sender, instance, **kwargs):
    if getattr(instance, "_keycloak_group_changed", False):
        people_group_id = instance.pk
        transaction.on_commit(
            lambda: sync_people_group_keycloak_members.delay(people_group_id)
        )
