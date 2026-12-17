from typing import Any

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import Group
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator

from apps.accounts.models import PeopleGroup, ProjectUser
from apps.accounts.serializers import (
    PeopleGroupLightSerializer,
    UserLighterSerializer,
)
from apps.commons.fields import (
    HiddenPrimaryKeyRelatedField,
    RecursiveField,
    UserMultipleIdRelatedField,
    WritableSerializerMethodField,
)
from apps.commons.models import GroupData
from apps.commons.serializers import (
    BaseLocationSerializer,
    OrganizationRelatedSerializer,
    ProjectRelatedSerializer,
    StringsImagesSerializer,
)
from apps.feedbacks.models import Comment, Follow
from apps.feedbacks.serializers import CommentSerializer
from apps.files.models import Image
from apps.files.serializers import ImageSerializer
from apps.modules.serializers import ModulesSerializers
from apps.notifications.tasks import notify_new_project, notify_project_changes
from apps.organizations.models import Organization, ProjectCategory, Template
from apps.organizations.serializers import (
    OrganizationLightSerializer,
    ProjectCategoryLightSerializer,
    ProjectTemplateSerializer,
)
from apps.skills.models import Tag
from apps.skills.serializers import TagRelatedField
from services.mistral.serializers import SimilaritySerializers
from services.translator.serializers import (
    auto_translated,
    generate_translated_fields,
)

from .exceptions import (
    AddProjectTeamGroupPermissionError,
    AddProjectTeamMemberPermissionError,
    AddProjectToOrganizationPermissionError,
    EmptyProjectDescriptionError,
    LinkProjectToSelfError,
    OnlyReviewerCanChangeStatusError,
    ProjectCategoryOrganizationError,
    ProjectMessageReplyOnReplyError,
    ProjectMessageReplyToSelfError,
    ProjectTabChangeTypeError,
    ProjectWithNoOrganizationError,
    RemoveLastProjectOwnerError,
)
from .models import (
    BlogEntry,
    Goal,
    LinkedProject,
    Location,
    Project,
    ProjectMessage,
    ProjectTab,
    ProjectTabItem,
)
from .utils import compute_project_changes, get_views_from_serializer


@auto_translated
class BlogEntrySerializer(
    StringsImagesSerializer,
    OrganizationRelatedSerializer,
    ProjectRelatedSerializer,
    serializers.ModelSerializer,
):
    string_images_fields: list[str] = ["content"]
    string_images_forbid_fields: list[str] = ["title"]
    string_images_upload_to: str = "blog_entry/images/"
    string_images_view: str = "BlogEntry-images-detail"
    string_images_process_template: bool = True

    project_id = serializers.PrimaryKeyRelatedField(
        many=False,
        write_only=True,
        queryset=Project.objects.all(),
        source="project",
    )
    images_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        queryset=Image.objects.all(),
        source="images",
        required=False,
    )
    images = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = BlogEntry
        fields = [
            "id",
            "title",
            "content",
            "created_at",
            "updated_at",
            # read only
            "images",
            # write only
            "project_id",
            "images_ids",
        ]

    @transaction.atomic
    def update(self, instance, validated_data):
        if "created_at" in self.initial_data:
            BlogEntry.objects.filter(id=instance.id).update(
                created_at=self.initial_data["created_at"]
            )
            instance.refresh_from_db()
        return super().update(instance, validated_data)

    def get_related_organizations(self) -> list[Organization]:
        """Retrieve the related organizations"""
        if "project" in self.validated_data:
            return self.validated_data["project"].get_related_organizations()
        return []

    def get_related_project(self) -> Project | None:
        """Retrieve the related projects"""
        if "project" in self.validated_data:
            return self.validated_data["project"]
        return None

    def get_string_images_kwargs(
        self, instance: BlogEntry, field_name: str, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Get additional kwargs for image processing based on the instance."""
        return {"project_id": instance.project.id}


@auto_translated
class GoalSerializer(
    StringsImagesSerializer,
    OrganizationRelatedSerializer,
    ProjectRelatedSerializer,
    serializers.ModelSerializer,
):
    string_images_forbid_fields: list[str] = ["title", "description"]

    project_id = serializers.PrimaryKeyRelatedField(
        many=False,
        write_only=True,
        queryset=Project.objects.all(),
        source="project",
    )

    class Meta:
        model = Goal
        fields = [
            "id",
            "title",
            "description",
            "deadline_at",
            "status",
            "project_id",
        ]

    def get_related_organizations(self) -> list[Organization]:
        """Retrieve the related organizations"""
        if "project" in self.validated_data:
            return self.validated_data["project"].get_related_organizations()
        return []

    def get_related_project(self) -> Project | None:
        """Retrieve the related projects"""
        if "project" in self.validated_data:
            return self.validated_data["project"]
        return None


@auto_translated
class ProjectSerializer(
    ModulesSerializers,
    SimilaritySerializers,
    StringsImagesSerializer,
    OrganizationRelatedSerializer,
    serializers.ModelSerializer,
):
    string_images_fields: list[str] = ["description"]
    string_images_forbid_fields: list[str] = ["title", "purpose"]
    string_images_upload_to: str = "project/images/"
    string_images_view: str = "Project-images-detail"
    string_images_process_template: bool = True

    tags = TagRelatedField(many=True, required=False)

    # read_only
    header_image = ImageSerializer(read_only=True)
    categories = ProjectCategoryLightSerializer(many=True, read_only=True)
    organizations = OrganizationLightSerializer(many=True, read_only=True)

    template = ProjectTemplateSerializer(read_only=True)
    views = serializers.SerializerMethodField()
    is_followed = serializers.SerializerMethodField(read_only=True)

    # write_only
    header_image_id = serializers.PrimaryKeyRelatedField(
        write_only=True,
        queryset=Image.objects.all(),
        source="header_image",
        required=False,
    )
    project_categories_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        queryset=ProjectCategory.objects.all(),
        source="categories",
        required=False,
    )
    organizations_codes = serializers.SlugRelatedField(
        write_only=True,
        slug_field="code",
        source="organizations",
        queryset=Organization.objects.all(),
        many=True,
        required=True,
    )
    images_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        queryset=Image.objects.all(),
        source="images",
        required=False,
    )
    template_id = serializers.PrimaryKeyRelatedField(
        required=False,
        write_only=True,
        queryset=Template.objects.all(),
        source="template",
    )

    class Meta:
        model = Project
        read_only_fields = ["is_locked", "slug"]
        fields = read_only_fields + [
            "id",
            "title",
            "description",
            "is_shareable",
            "purpose",
            "language",
            "publication_status",
            "life_status",
            "sdgs",
            "created_at",
            "updated_at",
            "deleted_at",
            "tags",
            # read only
            "header_image",
            "categories",
            # "last_comment",
            "organizations",
            "views",
            "template",
            "is_followed",
            # write_only
            "project_categories_ids",
            "header_image_id",
            "template_id",
            "organizations_codes",
            "images_ids",
            # "team",
            "modules",
        ]

    def get_is_followed(self, project: Project) -> dict[str, Any]:
        if "request" in self.context:
            user = self.context["request"].user
            if not user.is_anonymous:
                follow = Follow.objects.filter(follower=user, project=project)
                user_follow = follow.first()
                if user_follow:
                    return {"is_followed": True, "follow_id": user_follow.id}
        return {"is_followed": False, "follow_id": None}

    def get_string_images_kwargs(
        self, instance: Project, field_name: str, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        return {"project_id": instance.id}

    def get_related_organizations(self) -> list[Organization]:
        """Retrieve the related organizations"""
        if "organizations" in self.validated_data:
            return self.validated_data["organizations"]
        return []

    def create(self, validated_data):
        team = validated_data.pop("team", {})
        project = super().create(validated_data)
        ProjectAddTeamMembersSerializer().create({"project": project, **team})
        notify_new_project.delay(project.pk, self.context["request"].user.pk)
        return project

    def update(self, instance, validated_data):
        validated_data.pop("team", {})
        changes = compute_project_changes(instance, validated_data)
        notify_project_changes.delay(
            instance.pk, changes, self.context["request"].user.pk
        )
        return super().update(instance, validated_data)

    def validate_organizations_codes(self, value: list[Organization]):
        if len(value) < 1:
            raise ProjectWithNoOrganizationError
        request = self.context.get("request")
        if request:
            organizations_to_add = (
                [o for o in value if o not in self.instance.organizations.all()]
                if self.instance
                else value
            )
            if not all(
                request.user.has_perm("organizations.add_project", organization)
                for organization in organizations_to_add
            ):
                raise AddProjectToOrganizationPermissionError
        return value

    def validate_publication_status(self, value: str):
        request = self.context["request"]
        user = request.user
        if (
            not self.instance
            or self.instance.publication_status == value
            or not any(
                category.only_reviewer_can_publish
                for category in self.instance.categories.all()
            )
            or user.is_superuser
            or any(
                (o.admins.all() | o.facilitators.all()).contains(user)
                for o in self.instance.organizations.all()
            )
            or self.instance.reviewers.contains(user)
            or self.instance.reviewer_groups_users.contains(user)
        ):
            return value
        raise OnlyReviewerCanChangeStatusError

    # This is a fix to prevent bugs from hocus pocus
    # TODO: Remove this validation when history is implemented in the frontend
    def validate_description(self, value: str):
        if not self.instance:
            return value
        empty_descriptions = ["<p></p>", ""]
        if (
            self.instance.description not in empty_descriptions
            and value in empty_descriptions
        ):
            raise EmptyProjectDescriptionError
        return value

    def validate_categories(self, value: list[ProjectCategory]):
        organizations_codes = self.initial_data.get("organizations_codes", [])
        if self.instance and not organizations_codes:
            organizations_codes = self.instance.organizations.all().values_list(
                "code", flat=True
            )
        if not all(
            category.organization.code in organizations_codes for category in value
        ):
            raise ProjectCategoryOrganizationError
        return value

    get_views = get_views_from_serializer


@auto_translated
class ProjectLightSerializer(ProjectSerializer):
    is_featured = serializers.BooleanField(read_only=True, required=False)
    is_group_project = serializers.BooleanField(read_only=True, required=False)

    class Meta(ProjectSerializer.Meta):
        model = Project
        fields = [
            "id",
            "slug",
            "title",
            "purpose",
            "categories",
            "header_image",
            "language",
            "publication_status",
            "life_status",
            "created_at",
            "updated_at",
            "is_followed",
            "is_featured",
            "is_group_project",
            "updated_at",
            "tags",
        ]


@auto_translated
class ProjectSuperLightSerializer(ProjectLightSerializer):
    class Meta(ProjectLightSerializer.Meta):
        fields = ["id", "slug", "title", "purpose", "header_image"]


@auto_translated
class LocationSerializer(ProjectRelatedSerializer, BaseLocationSerializer):
    string_images_forbid_fields: list[str] = ["title", "description"]

    project = ProjectSuperLightSerializer(read_only=True)
    project_id = serializers.PrimaryKeyRelatedField(
        many=False,
        write_only=True,
        queryset=Project.objects.all(),
        source="project",
    )

    class Meta:
        model = Location
        fields = [
            "id",
            "title",
            "description",
            "lat",
            "lng",
            "type",
            "project",
            # write_only
            "project_id",
        ]

    def get_related_project(self) -> Project | None:
        """Retrieve the related projects"""
        if "project" in self.validated_data:
            return self.validated_data["project"]
        return None


class ProjectRemoveLinkedProjectSerializer(serializers.ModelSerializer):
    """Used to unlink projects from a project."""

    project_ids = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        queryset=Project.objects.all(),
        source="linked_projects",
    )

    class Meta:
        model = LinkedProject
        fields = ["project_ids"]


class LinkedProjectSerializer(serializers.ModelSerializer):
    project = ProjectLightSerializer(read_only=True)
    project_id = serializers.PrimaryKeyRelatedField(
        write_only=True, queryset=Project.objects.all(), source="project"
    )
    target_id = serializers.PrimaryKeyRelatedField(
        write_only=True, queryset=Project.objects.all(), source="target"
    )

    class Meta:
        model = LinkedProject
        fields = ["id", "project_id", "target_id", "project"]

    def run_validators(self, value):
        # ignore unique_together
        self.validators = [
            validator
            for validator in self.validators
            if not isinstance(validator, UniqueTogetherValidator)
        ]
        return super().run_validators(value)

    def validate(self, data):
        project = None
        target = None
        if "project" in data:
            project = data["project"]
        elif self.instance:
            project = self.instance.project

        if "target" in data:
            target = data["target"]
        elif self.instance:
            target = self.instance.target

        if project and target and project == target:
            raise LinkProjectToSelfError(target.title)

        return data

    def create(self, validate_data: dict) -> LinkedProject:
        linked, _ = LinkedProject.objects.get_or_create(
            project=validate_data["project"],
            target=validate_data["target"],
        )
        return linked

    def update(self, instance, validate_data: dict) -> LinkedProject:
        linked = LinkedProject.objects.filter(
            project=validate_data.get("project", instance.project),
            target=validate_data.get("target", instance.target),
        ).first()
        # already linked exists so delete it
        if linked:
            instance.delete()
        else:
            return super().update(instance, validate_data)

        return linked


class UserLighterSerializerKeycloakRelatedField(
    UserLighterSerializer, UserMultipleIdRelatedField
):
    def to_representation(self, instance):
        return UserLighterSerializer.to_representation(self, instance)

    def to_internal_value(self, data):
        return UserMultipleIdRelatedField.to_internal_value(self, data)


class PeopleGroupLightSerializerPrimaryKeyRelatedField(
    PeopleGroupLightSerializer, serializers.PrimaryKeyRelatedField
):
    def to_representation(self, instance):
        return PeopleGroupLightSerializer.to_representation(self, instance)

    def to_internal_value(self, data):
        return serializers.PrimaryKeyRelatedField.to_internal_value(self, data)

    def get_validators(self):
        # The input is a primary key resolved to a PeopleGroup instance, so the
        # model serializer validators (e.g. the UniqueTogetherValidator DRF
        # builds from PeopleGroup's conditional UniqueConstraint) don't apply.
        return []


class ProjectTeamMembersSerializer(UserLighterSerializer):
    role = serializers.CharField()

    class Meta(UserLighterSerializer.Meta):
        fields = UserLighterSerializer.Meta.fields + ("role",)


class ProjectGroupSerializer(PeopleGroupLightSerializer):
    role = serializers.SerializerMethodField()

    class Meta(PeopleGroupLightSerializer.Meta):
        fields = PeopleGroupLightSerializer.Meta.fields + ("role",)

    def get_role(self, instance: PeopleGroup):
        return instance.role


class ProjectAddTeamMembersSerializer(serializers.Serializer):
    project = HiddenPrimaryKeyRelatedField(
        required=False, write_only=True, queryset=Project.objects.all()
    )
    members = UserLighterSerializerKeycloakRelatedField(
        many=True, required=False, queryset=ProjectUser.objects.all()
    )
    owners = UserLighterSerializerKeycloakRelatedField(
        many=True, required=False, queryset=ProjectUser.objects.all()
    )
    reviewers = UserLighterSerializerKeycloakRelatedField(
        many=True, required=False, queryset=ProjectUser.objects.all()
    )
    member_groups = PeopleGroupLightSerializerPrimaryKeyRelatedField(
        many=True, required=False, queryset=PeopleGroup.objects.all()
    )
    owner_groups = PeopleGroupLightSerializerPrimaryKeyRelatedField(
        many=True, required=False, queryset=PeopleGroup.objects.all()
    )
    reviewer_groups = PeopleGroupLightSerializerPrimaryKeyRelatedField(
        many=True, required=False, queryset=PeopleGroup.objects.all()
    )

    def _validate_users(self, users: list[ProjectUser]) -> list[ProjectUser]:
        request = self.context.get("request")
        user = request.user if request else None
        if not user or not users or user.is_superuser:
            return users
        users_pks = {u.pk for u in users}
        visible_pks = set(
            user.get_user_queryset()
            .filter(pk__in=users_pks)
            .values_list("pk", flat=True)
        )
        if users_pks != visible_pks:
            raise AddProjectTeamMemberPermissionError
        return users

    def _validate_people_groups(
        self, people_groups: list[PeopleGroup]
    ) -> list[PeopleGroup]:
        request = self.context.get("request")
        user = request.user if request else None
        if not user or not people_groups or user.is_superuser:
            return people_groups
        people_groups_pks = {people_group.pk for people_group in people_groups}
        managed_pks = set(
            user.get_managed_groups()
            .filter(pk__in=people_groups_pks)
            .values_list("pk", flat=True)
        )
        if people_groups_pks != managed_pks:
            raise AddProjectTeamGroupPermissionError
        return people_groups

    def validate_members(self, value: list[ProjectUser]) -> list[ProjectUser]:
        return self._validate_users(value)

    def validate_owners(self, value: list[ProjectUser]) -> list[ProjectUser]:
        return self._validate_users(value)

    def validate_reviewers(self, value: list[ProjectUser]) -> list[ProjectUser]:
        return self._validate_users(value)

    def validate_member_groups(self, value: list[PeopleGroup]) -> list[PeopleGroup]:
        return self._validate_people_groups(value)

    def validate_owner_groups(self, value: list[PeopleGroup]) -> list[PeopleGroup]:
        return self._validate_people_groups(value)

    def validate_reviewer_groups(self, value: list[PeopleGroup]) -> list[PeopleGroup]:
        return self._validate_people_groups(value)

    def add_user(
        self, user: ProjectUser, project: Project, group: Group, role: str
    ) -> dict[str, Any]:
        created = not project.groups.filter(users=user).exists()
        if (
            group.name == project.get_reviewers().name
            and not group.users.all().exists()
            and any(
                category.only_reviewer_can_publish
                for category in project.categories.all()
            )
        ):
            project.publication_status = Project.PublicationStatus.PRIVATE
            project.save()
        user.groups.remove(*project.groups.filter(users=user))
        user.groups.add(group)
        return {
            "type": "projectuser",
            "created": created,
            "user": user,
            "project": project,
            "group": group,
            "role": role,
        }

    def add_people_group(
        self,
        people_group: PeopleGroup,
        project: Project,
        group: Group,
        role: str,
    ) -> dict[str, Any]:
        created = not project.groups.filter(people_groups=people_group).exists()
        people_group.groups.remove(*project.groups.filter(people_groups=people_group))
        people_group.groups.add(group)
        project.set_role_group_members(group)
        return {
            "type": "peoplegroup",
            "created": created,
            "people_group": people_group,
            "project": project,
            "group": group,
            "role": role,
        }

    def create(self, validated_data):
        validated_data = validated_data.get("team", validated_data)
        project = validated_data["project"]
        instances = []
        for role in [
            GroupData.Role.OWNERS,
            GroupData.Role.REVIEWERS,
            GroupData.Role.MEMBERS,
        ]:
            users = validated_data.get(role, [])
            group = getattr(project, f"get_{role}")()
            for user in users:
                instances.append(self.add_user(user, project, group, role))
        for role in [
            GroupData.Role.OWNER_GROUPS,
            GroupData.Role.REVIEWER_GROUPS,
            GroupData.Role.MEMBER_GROUPS,
        ]:
            people_groups = validated_data.get(role, [])
            group = getattr(project, f"get_{role}")()
            for people_group in people_groups:
                instances.append(
                    self.add_people_group(people_group, project, group, role)
                )
        return instances

    def to_internal_value(self, data):
        return {"team": dict(super().to_internal_value(data))}


class ProjectsByUserEmailsSerializer(serializers.Serializer):
    """Body of `POST /v1/project/by-user-emails/`.

    Plain strings, not `EmailField`: one malformed address in a spreadsheet
    must not reject the whole batch, it just matches nobody.
    """

    emails = serializers.ListField(
        child=serializers.CharField(allow_blank=True), max_length=5000
    )


class ProjectRemoveTeamMembersSerializer(serializers.Serializer):
    project = HiddenPrimaryKeyRelatedField(
        write_only=True, queryset=Project.objects.all()
    )
    users = UserMultipleIdRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=ProjectUser.objects.all(),
    )
    people_groups = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=PeopleGroup.objects.all(),
    )

    def validate_users(self, users: list[ProjectUser]) -> list[ProjectUser]:
        project = get_object_or_404(Project, pk=self.initial_data["project"])
        if all(owner in users for owner in project.get_owners().users.all()):
            raise RemoveLastProjectOwnerError
        return list(filter(lambda x: x.groups.filter(projects=project).exists(), users))

    def validate_people_groups(
        self, people_groups: list[PeopleGroup]
    ) -> list[PeopleGroup]:
        project = get_object_or_404(Project, pk=self.initial_data["project"])
        return list(
            filter(
                lambda x: x.groups.filter(projects=project).exists(),
                people_groups,
            )
        )

    def remove_users(self, validated_data):
        project = validated_data["project"]
        users = validated_data.get("users", [])
        for user in users:
            user.groups.remove(*project.groups.filter(users=user))
        return users

    def remove_people_groups(self, validated_data):
        project = validated_data["project"]
        people_groups = validated_data.get("people_groups", [])
        for people_group in people_groups:
            people_group.groups.remove(
                *project.groups.filter(people_groups=people_group)
            )
        project.set_role_groups_members()
        return people_groups

    def create(self, validated_data):
        return {
            "project": validated_data["project"],
            "users": self.remove_users(validated_data),
            "people_groups": self.remove_people_groups(validated_data),
        }


class ProjectVersionSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField(read_only=True)
    project_id = serializers.SerializerMethodField(read_only=True)
    categories = serializers.SerializerMethodField(read_only=True)
    tags = serializers.SerializerMethodField(read_only=True)
    members = serializers.SerializerMethodField(read_only=True)
    comments = serializers.SerializerMethodField(read_only=True)
    linked_projects = serializers.SerializerMethodField(read_only=True)
    delta = serializers.SerializerMethodField(read_only=True)

    def get_id(self, version) -> int:
        return version.pk

    def get_project_id(self, version) -> str:
        return version.id

    def get_delta(self, version) -> dict[str, str]:
        previous = version.prev_record
        while previous:
            previous_reason = previous.history_change_reason
            if previous_reason:
                delta = version.diff_against(
                    previous,
                    excluded_fields=[
                        f"{field}_{lang}"
                        for field in Project._auto_translated_fields
                        for lang in settings.REQUIRED_LANGUAGES
                    ],
                )
                return {
                    change.field: {
                        "old_version": change.old,
                        "new_version": change.new,
                    }
                    for change in delta.changes
                }
            previous = previous.prev_record
        return {}

    def get_categories(self, version) -> list[str]:
        categories_ids = version.categories.all().values_list(
            "projectcategory_id", flat=True
        )
        return ProjectCategory.objects.filter(id__in=categories_ids).values_list(
            "name", flat=True
        )

    def get_tags(self, version) -> list[str]:
        tags_ids = version.tags.all().values_list("tag_id", flat=True)
        return Tag.objects.filter(id__in=tags_ids).values_list("title", flat=True)

    def get_members(self, version) -> list[str]:
        members = Project.objects.get(id=version.id).get_all_members()
        return [m.get_full_name() for m in members]

    def get_comments(self, version) -> dict[str, Any]:
        comments = Comment.history.as_of(version.history_date).filter(
            project__id=version.id, deleted_at=None
        )
        return CommentSerializer(comments, many=True, context=self.context).data

    def get_linked_projects(self, version) -> dict[str, Any]:
        linked_projects = LinkedProject.history.as_of(version.history_date).filter(
            target__id=version.id
        )
        return LinkedProjectSerializer(
            linked_projects, many=True, context=self.context
        ).data

    class Meta:
        model = apps.get_model("projects", "HistoricalProject")
        fields = [
            "id",
            "project_id",
            "history_date",
            "history_change_reason",
            "delta",
            "title",
            "purpose",
            "description",
            "tags",
            "members",
            "comments",
            "linked_projects",
            "categories",
        ]


class ProjectVersionListSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField(read_only=True)
    project_id = serializers.SerializerMethodField(read_only=True)
    updated_fields = serializers.SerializerMethodField(read_only=True)

    def get_id(self, version) -> int:
        return version.pk

    def get_project_id(self, version) -> str:
        return version.id

    def get_updated_fields(self, version) -> list[str]:
        previous = version.prev_record
        while previous:
            previous_reason = previous.history_change_reason
            if previous_reason:
                delta = version.diff_against(previous)
                return [change.field for change in delta.changes]
            previous = previous.prev_record
        return []

    class Meta:
        model = apps.get_model("projects", "HistoricalProject")
        fields = [
            "id",
            "project_id",
            "history_date",
            "history_change_reason",
            "updated_fields",
        ]


@auto_translated
class ProjectMessageSerializer(
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_fields: list[str] = ["content"]
    string_images_upload_to: str = "project_messages/images/"
    string_images_view: str = "ProjectMessage-images-detail"

    content = WritableSerializerMethodField(write_field=serializers.CharField())
    reply_on = serializers.PrimaryKeyRelatedField(
        queryset=ProjectMessage.objects.all(), required=False, allow_null=True
    )

    # read_only
    author = UserLighterSerializer(read_only=True)
    replies = RecursiveField(read_only=True, many=True)
    images = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = ProjectMessage
        fields = [
            "id",
            "content",
            "created_at",
            "updated_at",
            "deleted_at",
            "reply_on",
            # read only
            "author",
            "replies",
            "images",
        ]

    def get_content(self, message: ProjectMessage) -> str:
        return "<deleted message>" if message.deleted_at else message.content

    def validate_reply_on(self, reply_on: ProjectMessage):
        if reply_on.reply_on is not None:
            raise ProjectMessageReplyOnReplyError
        if self.instance and self.instance.pk == reply_on.pk:
            raise ProjectMessageReplyToSelfError
        return reply_on

    def get_string_images_kwargs(
        self,
        instance: ProjectMessage,
        field_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Get additional kwargs for image processing based on the instance."""
        return {"project_id": instance.project.id}


@auto_translated
class ProjectTabSerializer(
    ModulesSerializers,
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_fields: list[str] = ["description"]
    string_images_forbid_fields: list[str] = ["title"]
    string_images_upload_to: str = "project_tabs/images/"
    string_images_view: str = "ProjectTab-images-detail"

    images = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Image.objects.all(), required=False
    )

    class Meta:
        model = ProjectTab
        read_only_fields = ["id", "slug", "modules"]
        fields = read_only_fields + [
            "type",
            "title",
            "description",
            "icon",
            "images",
            "show_preview",
            "show_tab",
            "order",
            "uuid",
        ]

    def validate_type(self, value: str):
        if self.instance and self.instance.type != value:
            raise ProjectTabChangeTypeError
        return value

    def get_string_images_kwargs(
        self, instance: ProjectTab, field_name: str, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Get additional kwargs for image processing based on the instance."""
        return {"project_id": instance.project.id}


@auto_translated
class ProjectTabItemSerializer(
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_fields: list[str] = ["content"]
    string_images_forbid_fields: list[str] = ["title"]
    string_images_upload_to: str = "project_tab_items/images/"
    string_images_view: str = "ProjectTabItem-images-detail"

    images = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Image.objects.all(), required=False
    )

    class Meta:
        model = ProjectTabItem
        read_only_fields = ["id", "created_at", "updated_at"]
        fields = read_only_fields + ["title", "content", "images"]

    def get_string_images_kwargs(
        self,
        instance: ProjectTabItem,
        field_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Get additional kwargs for image processing based on the instance."""
        return {
            "project_id": instance.tab.project.id,
            "tab_id": instance.tab.id,
        }


@generate_translated_fields(("title", "description"))
class GeneralLocationSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    description = serializers.CharField()
    content_id = serializers.CharField()
    content_type = serializers.CharField()
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    type = serializers.CharField()
