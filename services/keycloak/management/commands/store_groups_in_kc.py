from django.core.management.base import BaseCommand

from apps.accounts.models import PeopleGroup
from apps.organizations.models import Organization
from services.keycloak.tasks import (
    _sync_people_group_keycloak_members,
    sync_organization_keycloak_members,
)


class Command(BaseCommand):
    help = (
        "Create the keycloak groups of all organizations and people groups with a "
        "keycloak_code, and add their members to them. "
        "Nobody is removed from keycloak groups."
    )

    def handle(self, *args, **options):
        for organization in Organization.objects.all():
            self.stdout.write(f"Syncing organization {organization.code}")
            sync_organization_keycloak_members(organization.id)
        people_groups = (
            PeopleGroup.objects.exclude(keycloak_code="")
            .filter(organization__isnull=False)
            .select_related("organization")
        )
        for people_group in people_groups:
            self.stdout.write(
                "Syncing people group "
                f"{people_group.organization.code}/{people_group.keycloak_code}"
            )
            _sync_people_group_keycloak_members(people_group.id)
        self.stdout.write(self.style.SUCCESS("Done"))
