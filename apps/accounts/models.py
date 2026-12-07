import math
import uuid
from contextlib import suppress
from datetime import date
from functools import cached_property
from typing import Any, Optional, TypeVar

from django.contrib.auth.models import AbstractUser, Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.fields import ArrayField
from django.core.validators import MaxValueValidator
from django.db import models, transaction
from django.db.models import Q, QuerySet, UniqueConstraint
from django.db.models.manager import Manager
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from guardian.shortcuts import get_objects_for_user
from keycloak import KeycloakGetError

from apps.accounts.utils import (
    default_onboarding_status,
    get_default_group,
    get_group_permissions,
    get_superadmins_group,
)
from apps.commons.enums import SDG, Language
from apps.commons.mixins import (
    HasEmbedding,
    HasMultipleIDs,
    HasOwner,
    HasPermissionsSetup,
    HasRelatedLocationContent,
    HasRelatedModules,
    OrganizationRelated,
)
from apps.commons.models import GroupData
from apps.commons.queryset import MultipleIdsQuerySet
from apps.newsfeed.models import Event, Instruction, News
from apps.organizations.models import Organization
from apps.projects.models import AbstractLocation, Project
from apps.skills.models import Skill
from services.keycloak.exceptions import RemoteKeycloakAccountNotFound
from services.keycloak.interface import KeycloakService
from services.keycloak.models import KeycloakAccount
from services.translator.mixins import HasAutoTranslatedFields

M = TypeVar("M", bound=models.Model)


class PeopleGroupLocation(
    HasRelatedLocationContent, OrganizationRelated, AbstractLocation
):
    """base location for group"""

    organization_query_string: str = "people_group__organization"

    people_group = models.ForeignKey(
        "accounts.PeopleGroup",
        on_delete=models.CASCADE,
        related_name="locations",
    )

    @classmethod
    def get_related_content(cls):
        return cls.people_group.field.name

    def get_related_organizations(self) -> list["Organization"]:
        return [self.people_group.organization]


class PeopleGroup(
    HasEmbedding,
    HasRelatedModules,
    HasAutoTranslatedFields,
    HasMultipleIDs,
    HasPermissionsSetup,
    OrganizationRelated,
    models.Model,
):
    """
    A group of users.
    This model is used to group people together, for example to display them on a page.

    Attributes:
    ----------
        people_id: CharField
            The id of the group in the People database.
        name: CharField
            The name of the group.
        description: TextField
            The description of the group.
        short_description: TextField
            Short description of the group in one line.
        email: EmailField
            The contact email of the group.
        sdgs: ArrayField
            UN Sustainable Development Goals this group try to achieve.
        parent: ForeignKey
            The parent group of this group.
        organization: ForeignKey
            The organization this group belongs to.
        header_image: ForeignKey
            The header image of the group.
        logo: ForeignKey
            The logo of the group.
        featured_projects: ManyToManyField
            The projects this group wants to put forward.
        groups: ManyToManyField
            The permission groups related to this group.
        publication_status: CharField
            The visibility setting of the group.
    """

    auto_translated_fields: list[str] = [
        "html:description",
        "short_description",
    ]
    slugified_fields: list[str] = ["name"]
    slug_prefix: str = "group"

    class PublicationStatus(models.TextChoices):
        """Visibility setting of a people group."""

        PUBLIC = "public"
        PRIVATE = "private"
        ORG = "org"

    name = models.CharField(max_length=255, blank=True)
    slug = models.SlugField(unique=True)
    outdated_slugs = ArrayField(models.SlugField(), default=list)
    description = models.TextField(blank=True)
    short_description = models.TextField(blank=True)
    email = models.EmailField(blank=True)
    sdgs = ArrayField(
        models.PositiveSmallIntegerField(choices=SDG.choices, unique=True),
        len(SDG),
        default=list,
        null=True,
    )
    parent = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, related_name="children"
    )
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        null=True,
        related_name="people_groups",
    )
    header_image = models.ForeignKey(
        "files.Image",
        on_delete=models.SET_NULL,
        null=True,
        related_name="people_group_header",
    )
    logo_image = models.ForeignKey(
        "files.Image",
        on_delete=models.SET_NULL,
        null=True,
        related_name="people_group_logo",
    )
    featured_projects = models.ManyToManyField(
        "projects.Project", related_name="people_groups"
    )
    groups = models.ManyToManyField(Group, related_name="people_groups")
    publication_status = models.CharField(
        max_length=10,
        choices=PublicationStatus.choices,
        default=PublicationStatus.ORG,
        verbose_name=_("visibility"),
    )
    is_root = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    permissions_up_to_date = models.BooleanField(default=False)

    tags = models.ManyToManyField("skills.Tag", related_name="people_groups")

    objects = MultipleIdsQuerySet.as_manager()

    class Meta:
        constraints = [
            UniqueConstraint(
                name="unique_root_group_per_organization",
                fields=["organization"],
                condition=Q(is_root=True),
            )
        ]
        permissions = (("add_to_project", "Can add the group to a project's team"),)

    def __str__(self) -> str:
        return str(self.name)

    @classmethod
    def get_id_field_name(cls, object_id: Any) -> str:
        """Get the name of the field which contains the given ID."""
        try:
            int(object_id)
            return "id"
        except ValueError:
            return "slug"

    def get_related_organizations(self) -> list["Organization"]:
        """Return the organizations related to this model."""
        return [self.organization] if self.organization else []

    @property
    def content_type(self) -> ContentType:
        """Return the content type of the model."""
        return ContentType.objects.get_for_model(PeopleGroup)

    @classmethod
    def update_or_create_root(cls, organization: "Organization"):
        root_group, _ = (
            cls.objects.prefetch_related("children")
            .select_related("organization")
            .update_or_create(
                organization=organization,
                is_root=True,
                defaults={"name": organization.name},
            )
        )
        return root_group

    @classmethod
    def get_default_managers_permissions(cls) -> QuerySet[Permission]:
        content_type = ContentType.objects.get_for_model(cls)
        return Permission.objects.filter(content_type=content_type)

    @classmethod
    def get_default_members_permissions(cls) -> QuerySet[Permission]:
        content_type = ContentType.objects.get_for_model(cls)
        return Permission.objects.filter(
            content_type=content_type, codename="view_peoplegroup"
        )

    @classmethod
    def get_default_leaders_permissions(cls) -> QuerySet[Permission]:
        content_type = ContentType.objects.get_for_model(cls)
        return Permission.objects.filter(content_type=content_type)

    def setup_permissions(self, user: Optional["ProjectUser"] = None):
        """Setup the group with default permissions."""
        managers = self.setup_group_object_permissions(
            self.get_managers(), self.get_default_managers_permissions()
        )
        members = self.setup_group_object_permissions(
            self.get_members(), self.get_default_members_permissions()
        )
        leaders = self.setup_group_object_permissions(
            self.get_leaders(), self.get_default_leaders_permissions()
        )
        if user:
            managers.users.add(user)
        self.groups.add(managers, members, leaders)
        self.permissions_up_to_date = True
        self.save(update_fields=["permissions_up_to_date"])

    def get_managers(self) -> Group:
        """Return the managers group."""
        return self.get_or_create_group(GroupData.Role.MANAGERS)

    def get_members(self) -> Group:
        """Return the members group."""
        return self.get_or_create_group(GroupData.Role.MEMBERS)

    def get_leaders(self) -> Group:
        """Return the leaders group."""
        return self.get_or_create_group(GroupData.Role.LEADERS)

    @property
    def managers(self) -> QuerySet["ProjectUser"]:
        return self.get_managers().users

    @property
    def members(self) -> QuerySet["ProjectUser"]:
        return self.get_members().users

    @property
    def leaders(self) -> QuerySet["ProjectUser"]:
        return self.get_leaders().users

    def get_all_members(self) -> QuerySet["ProjectUser"]:
        """Return the all members."""
        return (
            self.managers.all() | self.members.all() | self.leaders.all()
        ).distinct()

    def set_role_groups_members(self):
        projects = Project.objects.filter(groups__people_groups=self).distinct()
        if projects.exists():
            for project in projects:
                for group in project.groups.filter(people_groups=self):
                    project.set_role_group_members(group)


class ProjectUser(
    HasRelatedModules,
    HasAutoTranslatedFields,
    HasEmbedding,
    HasMultipleIDs,
    HasOwner,
    OrganizationRelated,
    AbstractUser,
):
    """
    Override Django base user by a user of projects app
    """

    organization_query_string: str = "groups__organizations"
    auto_translated_fields: list[str] = [
        "html:description",
        "short_description",
        "job",
    ]
    slugified_fields: list[str] = ["given_name", "family_name"]
    slug_prefix: str = "user"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._project_queryset: QuerySet[Project] | None = None
        self._user_queryset: QuerySet[ProjectUser] | None = None
        self._people_group_queryset: QuerySet[PeopleGroup] | None = None
        self._news_queryset: QuerySet[News] | None = None
        self._event_queryset: QuerySet[Event] | None = None
        self._instruction_queryset: QuerySet[Instruction] | None = None
        self._related_organizations: list[Organization] = None

    # AbstractUser unused fields
    username_validator = None
    username = None
    first_name = None
    last_name = None
    date_joined = None
    password = None
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    people_id = models.UUIDField(
        auto_created=False,
        unique=True,
        null=True,
        help_text="id of user in people",
    )
    external_id = models.CharField(
        max_length=255, blank=True, help_text="id of user in their organization"
    )
    email = models.CharField(max_length=255, unique=True)
    given_name = models.CharField(max_length=255, blank=True)
    family_name = models.CharField(max_length=255, blank=True)
    slug = models.SlugField(unique=True)
    outdated_slugs = ArrayField(models.SlugField(), default=list)
    groups = models.ManyToManyField(Group, related_name="users")
    language = models.CharField(
        max_length=2, choices=Language.choices, default=Language.default()
    )
    created_at = models.DateTimeField(auto_now_add=True)
    onboarding_status = models.JSONField(default=default_onboarding_status)
    signed_terms_and_conditions = models.JSONField(default=dict)

    # Profile fields
    birthdate = models.DateField(
        max_length=255,
        null=True,
        blank=True,
        validators=[MaxValueValidator(limit_value=date.today)],
    )
    pronouns = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    # TODO: remove these two fields in the future
    personal_description = models.TextField(blank=True)
    professional_description = models.TextField(blank=True)

    short_description = models.TextField(blank=True)
    location = models.TextField(blank=True)
    job = models.CharField(max_length=255, blank=True)
    profile_picture = models.ForeignKey(
        "files.Image", on_delete=models.SET_NULL, null=True, related_name="user"
    )
    sdgs = ArrayField(
        models.PositiveSmallIntegerField(choices=SDG.choices, unique=True),
        len(SDG),
        default=list,
        null=True,
    )

    # Social fields
    facebook = models.URLField(blank=True)
    mobile_phone = models.CharField(blank=True, max_length=255)
    linkedin = models.URLField(blank=True)
    medium = models.URLField(blank=True)
    website = models.CharField(blank=True, max_length=255)
    personal_email = models.EmailField(blank=True)
    skype = models.CharField(blank=True, max_length=255)
    landline_phone = models.CharField(blank=True, max_length=255)
    twitter = models.URLField(blank=True)

    objects = MultipleIdsQuerySet.as_manager()

    def __str__(self):
        return self.get_full_name()

    class Meta:
        permissions = (("get_user_by_email", "Can retrieve a user by email"),)

    @property
    def keycloak_id(self) -> uuid.UUID | None:
        if hasattr(self, "keycloak_account"):
            return str(self.keycloak_account.keycloak_id)
        return None

    @cached_property
    def is_superuser(self) -> bool:
        """
        Return True if user is in the superadmins group
        """
        group = get_superadmins_group()
        return self.groups.filter(pk=group.pk).exists()

    @cached_property
    def is_staff(self) -> bool:
        """
        Needs to return True if user can access admin site
        """
        return (
            self.is_superuser
            or get_objects_for_user(
                self, "organizations.access_admin", Organization
            ).exists()
        )

    @classmethod
    def get_id_field_name(cls, object_id: uuid.UUID | int | str) -> str:
        """Get the name of the field which contains the given ID."""
        try:
            uuid.UUID(object_id)
            return "keycloak_account__keycloak_id"
        except (ValueError, AttributeError):
            try:
                int(object_id)
                return "id"
            except ValueError:
                return "slug"

    @classmethod
    def get_main_id(
        cls, object_id: uuid.UUID | int | str, returned_field: str = "id"
    ) -> Any:
        try:
            return super().get_main_id(object_id, returned_field)
        except Http404 as e:
            try:
                user = cls.import_from_keycloak(object_id)
                return getattr(user, returned_field)
            except (KeycloakGetError, RemoteKeycloakAccountNotFound):
                raise Http404 from e

    @classmethod
    @transaction.atomic
    def import_from_keycloak(cls, keycloak_id: str) -> "ProjectUser":
        try:
            keycloak_user = KeycloakService.get_user(keycloak_id)
        except KeycloakGetError as err:
            raise RemoteKeycloakAccountNotFound from err
        user = cls.objects.create(
            email=keycloak_user.get("username", ""),
            given_name=keycloak_user.get("firstName", ""),
            family_name=keycloak_user.get("lastName", ""),
        )
        keycloak_account = KeycloakAccount.objects.create(
            keycloak_id=keycloak_id,
            username=keycloak_user.get("username", ""),
            email=keycloak_user.get("email", ""),
            user=user,
        )
        KeycloakService.set_user_projects_groups(keycloak_account)
        user.groups.add(get_default_group())
        return user

    def sync_groups_from_keycloak(self) -> "ProjectUser":
        with suppress(KeycloakGetError):
            keycloak_account = KeycloakService.set_user_projects_groups(
                self.keycloak_account
            )
            return keycloak_account.user
        return self

    def add_to_keycloak_group(self, organization: Organization):
        return KeycloakService.add_user_to_organization_group(
            self.keycloak_account, organization
        )

    def remove_from_keycloak_group(self, organization: Organization):
        return KeycloakService.remove_user_from_organization_group(
            self.keycloak_account, organization
        )

    def is_owned_by(self, user: "ProjectUser") -> bool:
        """Whether the given user is the owner of the object."""
        return self == user

    def get_owner(self) -> "ProjectUser":
        """Get the owner of the object."""
        return self

    def get_related_organizations(self) -> list["Organization"]:
        """Return the organizations related to this model."""
        if self._related_organizations is None:
            self._related_organizations = list(self.get_organizations_queryset())
        return self._related_organizations

    def get_organizations_queryset(self) -> QuerySet["Organization"]:
        qs = Organization.objects.filter(groups__users=self).distinct()
        if self.is_superuser:
            return Organization.objects.all()
        return qs

    def get_full_name(self) -> str:
        """Return the first_name plus the last_name, with a space in between."""
        return f"{self.given_name.capitalize()} {self.family_name.capitalize()}".strip()

    def _subquery_filter(self, queryset: QuerySet[M]) -> QuerySet[M]:
        return queryset.model.objects.filter(
            id__in=queryset.values_list("id", flat=True)
        )

    def get_project_queryset(self) -> QuerySet["Project"]:
        """get Project queryset

        :return: the queryset filtered of Project
        """

        if self._project_queryset is not None:
            return self._project_queryset

        if self.is_superuser:
            self._project_queryset = Project.objects.all()
            return self._project_queryset

        queryset = Project.objects.filter(
            Q(publication_status=Project.PublicationStatus.PUBLIC)
            | Q(
                publication_status=Project.PublicationStatus.ORG,
                organizations__in=get_objects_for_user(
                    self, "organizations.view_org_project"
                ),
            )
            | Q(
                organizations__in=get_objects_for_user(
                    self, "organizations.view_project"
                )
            )
            | Q(id__in=get_objects_for_user(self, "projects.view_project"))
        ).distinct()
        self._project_queryset = self._subquery_filter(queryset)
        return self._project_queryset

    def get_news_queryset(self) -> QuerySet["News"]:
        if self._news_queryset is not None:
            return self._news_queryset

        if self.is_superuser:
            self._news_queryset = News.objects.all()
            return self._news_queryset

        groups = PeopleGroup.objects.filter(groups__users=self)
        organizations = self.get_organizations_queryset()
        queryset = News.objects.filter(
            Q(visible_by_all=True)
            | Q(people_groups__in=groups)
            | (Q(organization__in=organizations) & Q(people_groups__isnull=True))
            | Q(organization__in=get_objects_for_user(self, "organizations.view_news"))
        ).distinct()
        self._news_queryset = self._subquery_filter(queryset)
        return self._news_queryset

    def get_instruction_queryset(self) -> QuerySet["Instruction"]:
        if self._instruction_queryset is not None:
            return self._instruction_queryset

        if self.is_superuser:
            self._instruction_queryset = Instruction.objects.all()
            return self._instruction_queryset

        groups = PeopleGroup.objects.filter(groups__users=self)
        organizations = self.get_organizations_queryset()
        queryset = Instruction.objects.filter(
            Q(visible_by_all=True)
            | Q(people_groups__in=groups)
            | (Q(organization__in=organizations) & Q(people_groups__isnull=True))
            | Q(
                organization__in=get_objects_for_user(
                    self, "organizations.view_instruction"
                )
            )
        ).distinct()
        self._instruction_queryset = self._subquery_filter(queryset)
        return self._instruction_queryset

    def get_event_queryset(self) -> QuerySet["Event"]:
        if self._event_queryset is not None:
            return self._event_queryset

        if self.is_superuser:
            self._event_queryset = Event.objects.all()
            return self._event_queryset

        groups = PeopleGroup.objects.filter(groups__users=self)
        organizations = self.get_organizations_queryset()
        queryset = Event.objects.filter(
            Q(visible_by_all=True)
            | Q(people_groups__in=groups)
            | (Q(organization__in=organizations) & Q(people_groups__isnull=True))
            | Q(organization__in=get_objects_for_user(self, "organizations.view_event"))
        ).distinct()
        self._event_queryset = self._subquery_filter(queryset)
        return self._event_queryset

    def get_user_queryset(self) -> QuerySet["ProjectUser"]:
        """get ProjectUser queryset

        :return: the queryset filtered of ProjectUser
        """

        if self._user_queryset is not None:
            return self._user_queryset

        if self.is_superuser:
            self._user_queryset = ProjectUser.objects.all()
            return self._user_queryset

        queryset = ProjectUser.objects.filter(
            Q(id=self.id)
            | Q(
                privacy_settings__publication_status=PrivacySettings.PrivacyChoices.PUBLIC
            )
            | Q(
                privacy_settings__publication_status=PrivacySettings.PrivacyChoices.ORGANIZATION,
                groups__organizations__in=get_objects_for_user(
                    self, "organizations.view_org_projectuser"
                ),
            )
            | Q(
                groups__organizations__in=get_objects_for_user(
                    self, "organizations.view_projectuser"
                )
            )
        ).distinct()
        self._user_queryset = self._subquery_filter(queryset)
        return self._user_queryset

    def get_people_group_queryset(self) -> QuerySet["PeopleGroup"]:
        """get peopleGroup list authorized from the user requested

        :return: the queryset filtered of PeopleGroup
        """
        if self._people_group_queryset is not None:
            return self._people_group_queryset

        if self.is_superuser:
            self._people_group_queryset = PeopleGroup.objects.all()
            return self._people_group_queryset

        queryset = PeopleGroup.objects.filter(
            Q(publication_status=PeopleGroup.PublicationStatus.PUBLIC)
            | Q(id__in=get_objects_for_user(self, "accounts.view_peoplegroup"))
            | Q(
                publication_status=PeopleGroup.PublicationStatus.ORG,
                organization__in=get_objects_for_user(
                    self, "organizations.view_org_peoplegroup"
                ),
            )
            | Q(
                organization__in=get_objects_for_user(
                    self, "organizations.view_peoplegroup"
                )
            )
        ).distinct()
        self._people_group_queryset = self._subquery_filter(queryset)
        return self._people_group_queryset

    def get_managed_groups(self) -> QuerySet["PeopleGroup"]:
        """PeopleGroups this user can add to a project's team."""
        if self.is_superuser:
            return PeopleGroup.objects.all()
        return PeopleGroup.objects.filter(
            Q(id__in=get_objects_for_user(self, "accounts.add_to_project"))
            | Q(
                organization__in=get_objects_for_user(
                    self, "organizations.add_groups_to_project"
                )
            )
        )

    def get_project_related_queryset(
        self, queryset: QuerySet, project_related_name: str = "project"
    ) -> QuerySet["Project"]:
        return queryset.filter(
            **{f"{project_related_name}__in": self.get_project_queryset()}
        )

    def get_user_related_queryset(
        self, queryset: QuerySet, user_related_name: str = "user"
    ) -> QuerySet["ProjectUser"]:
        return queryset.filter(**{f"{user_related_name}__in": self.get_user_queryset()})

    def get_people_group_related_queryset(
        self,
        queryset: QuerySet,
        people_group_related_name: str = "people_group",
    ) -> QuerySet["PeopleGroup"]:
        return queryset.filter(
            **{f"{people_group_related_name}__in": self.get_people_group_queryset()}
        )

    def get_news_related_queryset(
        self, queryset: QuerySet, news_related_name: str = "news"
    ) -> QuerySet["News"]:
        return queryset.filter(**{f"{news_related_name}__in": self.get_news_queryset()})

    def get_instruction_related_queryset(
        self, queryset: QuerySet, instruction_related_name: str = "instruction"
    ) -> QuerySet["Instruction"]:
        return queryset.filter(
            **{f"{instruction_related_name}__in": self.get_instruction_queryset()}
        )

    def get_event_related_queryset(
        self, queryset: QuerySet, event_related_name: str = "event"
    ) -> QuerySet["Event"]:
        return queryset.filter(
            **{f"{event_related_name}__in": self.get_event_queryset()}
        )

    def get_skills_queryset(self) -> QuerySet["Skill"]:
        if self.is_superuser:
            return Skill.objects.all()

        filters = (
            # own user
            Q(user__pk=self.pk)
            |
            # public all user quand see
            Q(user__privacy_settings__skills=PrivacySettings.PrivacyChoices.PUBLIC)
            # only user in same orga
            | Q(
                user__privacy_settings__skills=PrivacySettings.PrivacyChoices.ORGANIZATION,
                user__groups__organizations__in=self.get_organizations_queryset(),
            )
        )

        org_admin = Group.objects.filter(
            Q(
                organizations__isnull=False,
                organizations__in=self.get_organizations_queryset(),
                users=self,
            )
            & (
                Q(data__role=GroupData.Role.ADMINS)
                | Q(data__role=GroupData.Role.FACILITATORS)
            )
        )
        filters |= Q(
            user__privacy_settings__skills=PrivacySettings.PrivacyChoices.HIDE,
            user__groups__organizations__in=Organization.objects.filter(
                groups__in=org_admin
            ),
        )

        return Skill.objects.filter(filters).distinct()

    def can_see_project(self, project: "Project") -> bool:
        """Whether the user can see the project."""
        return self.get_project_queryset().contains(project)

    def get_permissions_representations(self) -> list[str]:
        """Return a list of the permissions representations."""
        groups_permissions = [
            get_group_permissions(group)
            for group in self.groups.select_related("data")
            .prefetch_related("permissions")
            .all()
        ]
        groups_permissions = [
            permission
            for group_permissions in groups_permissions
            for permission in group_permissions
        ]
        return list(set(groups_permissions))

    def get_instance_permissions_representations(self) -> list[str]:
        """Return a list of the instance permissions representations."""
        groups = self.groups.exclude(
            projects=None, people_groups=None, organizations=None
        )
        groups_permissions = [get_group_permissions(group) for group in groups]
        groups_permissions = [
            permission
            for group_permissions in groups_permissions
            for permission in group_permissions
        ]
        return list(set(groups_permissions))

    def _get_score_instance(self) -> "UserScore":
        try:
            return self.score
        except ProjectUser.score.RelatedObjectDoesNotExist:
            self.score = UserScore(user=self)
            return self.score

    def get_or_create_score(self) -> "UserScore":
        score = self._get_score_instance()
        if not score.pk:
            score.set_score()
            score.save()
        return score

    def calculate_score(self) -> "UserScore":
        score = self._get_score_instance()
        score.set_score()
        return score

    def is_researcher(self) -> bool:
        return hasattr(self, "researcher")


class UserScore(models.Model):
    user = models.OneToOneField(
        "accounts.ProjectUser", on_delete=models.CASCADE, related_name="score"
    )
    completeness = models.FloatField(default=0)
    activity = models.FloatField(default=0)
    score = models.FloatField(default=0)

    def get_completeness(self) -> float:
        has_job = bool(self.user.job)

        skills_level = (
            self.user.skills.all().values_list("level", flat=True).distinct("level")
        )
        has_expert_skills = 4 in skills_level
        has_competent_skills = 3 in skills_level
        has_rich_content = (
            "<img" in self.user.description or "<iframe" in self.user.description
        )
        description_length = len(self.user.description)
        return (
            int(has_job)
            + int(has_expert_skills)
            + int(has_competent_skills)
            + int(has_rich_content)
            + math.log10(1 + description_length)
        )

    def get_activity(self) -> float:
        last_activity = self.user.last_login
        if last_activity:
            weeks_since_last_activity = (
                timezone.localtime(timezone.now()) - last_activity
            ).days / 7
            return 5 / (1 + weeks_since_last_activity)
        return 0

    def set_score(self) -> "UserScore":
        completeness = self.get_completeness()
        activity = self.get_activity()
        score = completeness + activity
        self.completeness = completeness
        self.activity = activity
        self.score = score
        return self


class PrivacySettings(models.Model, HasOwner):
    class PrivacyChoices(models.TextChoices):
        HIDE = "hide"
        ORGANIZATION = "org"
        PUBLIC = "pub"

    PRIVACY_CHARFIELD = {"max_length": 4, "choices": PrivacyChoices.choices}

    user = models.OneToOneField(
        ProjectUser, on_delete=models.CASCADE, related_name="privacy_settings"
    )
    publication_status = models.CharField(
        **PRIVACY_CHARFIELD, default=PrivacyChoices.PUBLIC
    )
    profile_picture = models.CharField(
        **PRIVACY_CHARFIELD, default=PrivacyChoices.ORGANIZATION
    )
    skills = models.CharField(**PRIVACY_CHARFIELD, default=PrivacyChoices.PUBLIC)
    mobile_phone = models.CharField(
        **PRIVACY_CHARFIELD, default=PrivacyChoices.ORGANIZATION
    )
    email = models.CharField(**PRIVACY_CHARFIELD, default=PrivacyChoices.ORGANIZATION)
    socials = models.CharField(**PRIVACY_CHARFIELD, default=PrivacyChoices.ORGANIZATION)

    def is_owned_by(self, user: "ProjectUser") -> bool:
        """Whether the given user is the owner of the object."""
        return self.user == user

    def get_owner(self):
        """Get the owner of the object."""
        return self.user


class UserSettings(models.Model, HasOwner):
    user = models.OneToOneField(
        ProjectUser, on_delete=models.CASCADE, related_name="settings"
    )

    events = models.BooleanField(default=True)
    news = models.BooleanField(default=True)
    announcements = models.BooleanField(default=True)
    publications = models.BooleanField(default=True)
    profiles = models.BooleanField(default=True)
    projects = models.BooleanField(default=True)
    groups = models.BooleanField(default=True)
    fundings = models.BooleanField(default=True)

    def is_owned_by(self, user: "ProjectUser") -> bool:
        """Whether the given user is the owner of the object."""
        return self.user == user

    def get_owner(self):
        """Get the owner of the object."""
        return self.user


class AnonymousUser:
    """An anonymous user with most of the same feature as `ProjectUser`."""

    id = None
    pk = None
    keycloak_id = None
    people_id = None
    given_name = "Anonymous"
    family_name = "User"
    email = ""
    username = ""
    is_superuser = False
    is_authenticated = False
    is_anonymous = True
    _groups = Group.objects.none()
    _user_queryset = None
    _project_queryset = None
    _people_group_queryset = None
    _news_queryset = None
    _event_queryset = None
    _instruction_queryset = None

    def __str__(self) -> str:
        return "AnonymousUser"

    def __eq__(self, other) -> bool:
        return isinstance(other, self.__class__)

    def __hash__(self) -> int:
        return 1

    @property
    def groups(self) -> Manager:
        return self._groups

    def get_full_name(self):
        """Return the first_name plus the last_name, with a space in between."""
        return f"{self.given_name} {self.family_name}".strip()

    @classmethod
    def serialize(cls, with_permissions=True):
        data = {
            "id": cls.id,
            "keycloak_id": cls.keycloak_id,
            "people_id": cls.people_id,
            "email": cls.email,
            "given_name": cls.given_name,
            "family_name": cls.family_name,
            "pronouns": "",
            "job": "Anonymous user",
            "profile_picture": None,
        }
        if with_permissions:
            return {
                **data,
                "groups": [g.representation for g in cls.groups.all()],
            }
        return data

    def get_project_queryset(self) -> QuerySet["Project"]:
        if self._project_queryset is None:
            self._project_queryset = Project.objects.filter(
                publication_status=Project.PublicationStatus.PUBLIC
            )
        return self._project_queryset.distinct()

    def get_news_queryset(self) -> QuerySet["News"]:
        if self._news_queryset is None:
            self._news_queryset = News.objects.filter(visible_by_all=True)
        return self._news_queryset.distinct()

    def get_event_queryset(self) -> QuerySet["Event"]:
        if self._event_queryset is None:
            self._event_queryset = Event.objects.filter(visible_by_all=True)
        return self._event_queryset.distinct()

    def get_instruction_queryset(self) -> QuerySet["Instruction"]:
        if self._instruction_queryset is None:
            self._instruction_queryset = Instruction.objects.filter(visible_by_all=True)
        return self._instruction_queryset.distinct()

    def get_user_queryset(self) -> QuerySet["ProjectUser"]:
        if self._user_queryset is None:
            self._user_queryset = ProjectUser.objects.filter(
                privacy_settings__publication_status=PrivacySettings.PrivacyChoices.PUBLIC
            )
        return self._user_queryset.distinct()

    def get_people_group_queryset(self) -> QuerySet["PeopleGroup"]:
        if self._people_group_queryset is None:
            self._people_group_queryset = PeopleGroup.objects.filter(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC
            )
        return self._people_group_queryset.distinct()

    def get_project_related_queryset(
        self, queryset: QuerySet, project_related_name: str = "project"
    ):
        return queryset.filter(
            **{
                f"{project_related_name}__publication_status": Project.PublicationStatus.PUBLIC
            }
        )

    def get_user_related_queryset(
        self, queryset: QuerySet, user_related_name: str = "user"
    ):
        return queryset.filter(
            **{
                f"{user_related_name}__privacy_settings__publication_status": PrivacySettings.PrivacyChoices.PUBLIC
            }
        )

    def get_people_group_related_queryset(
        self,
        queryset: QuerySet,
        people_group_related_name: str = "people_group",
    ) -> QuerySet["PeopleGroup"]:
        return queryset.filter(
            **{
                f"{people_group_related_name}__publication_status": PeopleGroup.PublicationStatus.PUBLIC
            }
        )

    def get_news_related_queryset(
        self, queryset: QuerySet, news_related_name: str = "news"
    ) -> QuerySet["News"]:
        return queryset.filter(**{f"{news_related_name}__visible_by_all": True})

    def get_instruction_related_queryset(
        self, queryset: QuerySet, instruction_related_name: str = "instruction"
    ) -> QuerySet["Instruction"]:
        return queryset.filter(**{f"{instruction_related_name}__visible_by_all": True})

    def get_event_related_queryset(
        self, queryset: QuerySet, event_related_name: str = "event"
    ) -> QuerySet["Event"]:
        return queryset.filter(**{f"{event_related_name}__visible_by_all": True})

    def can_see_project(self, project):
        return project.publication_status == Project.PublicationStatus.PUBLIC

    def get_permissions_representations(self):
        """Return a list of the permissions representations."""
        return []

    def get_organizations_queryset(self) -> QuerySet[Organization]:
        """Return the organizations related to this model."""
        return Organization.objects.none()

    def get_related_organizations(self) -> list["Organization"]:
        """Return the organizations related to this model."""
        return list(self.get_organizations_queryset())

    def get_skills_queryset(self) -> QuerySet["Skill"]:
        return Skill.objects.filter(
            user__privacy_settings__skills=PrivacySettings.PrivacyChoices.PUBLIC
        )

    def is_researcher(self):
        return False


class InvitationUser(AnonymousUser):
    def __init__(self, invitation):
        self.invitation = invitation

    is_authenticated = True
    _permissions = Permission.objects.filter(codename__in=["add_projectuser"])

    def has_perm(self, perm, obj=None):
        return perm == "accounts.add_projectuser"


class InternalAdmin(AnonymousUser):
    """internal admim user (he have access to all models)"""

    def get_project_queryset(self):
        return Project.objects.all()

    def get_news_queryset(self):
        return News.objects.all()

    def get_event_queryset(self):
        return Event.objects.all()

    def get_instruction_queryset(self):
        return Instruction.objects.all()

    def get_user_queryset(self):
        return ProjectUser.objects.all()

    def get_people_group_queryset(self):
        return PeopleGroup.objects.all()

    def _query_function(self, queryset, *ar, **kw):
        return queryset

    get_project_related_queryset = _query_function
    get_user_related_queryset = _query_function
    get_people_group_related_queryset = _query_function
    get_news_related_queryset = _query_function
    get_instruction_related_queryset = _query_function
    get_event_related_queryset = _query_function

    def get_organizations_queryset(self) -> QuerySet[Organization]:
        """Return the organizations related to this model."""
        return Organization.objects.all()

    def get_skills_queryset(self) -> QuerySet["Skill"]:
        return Skill.objects.all()
