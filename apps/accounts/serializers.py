import uuid
from contextlib import suppress
from functools import cached_property

from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from apps.commons.fields import (
    HiddenPrimaryKeyRelatedField,
    PrivacySettingProtectedCharField,
    PrivacySettingProtectedEmailField,
    PrivacySettingProtectedMethodField,
    UserMultipleIdRelatedField,
)
from apps.commons.mixins import HasPermissionsSetup
from apps.commons.models import GroupData
from apps.commons.serializers import (
    BaseLocationSerializer,
    PrivacySerializer,
    StringsImagesSerializer,
)
from apps.files.models import Image
from apps.files.serializers import ImageSerializer
from apps.modules.serializers import ModulesSerializers
from apps.organizations.models import Organization
from apps.projects.models import Project
from apps.skills.serializers import TagRelatedField
from services.crisalid.serializers import (
    ResearcherSerializerLight,
    ResearcherSerializerSuperLight,
    StructureSerializer,
    StructureSuperLightSerializer,
)
from services.mistral.serializers import SimilaritySerializers
from services.translator.serializers import auto_translated

from .exceptions import (
    FeaturedProjectPermissionDeniedError,
    GroupHierarchyLoopError,
    GroupOrganizationChangeError,
    NonRootGroupParentError,
    ParentGroupOrganizationError,
    RootGroupParentError,
    UserRoleAssignmentError,
    UserRolePermissionDeniedError,
)
from .models import (
    AnonymousUser,
    PeopleGroup,
    PeopleGroupLocation,
    PrivacySettings,
    ProjectUser,
    UserSettings,
)
from .utils import get_default_group, get_instance_from_group

# USER


class PrivacySettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = PrivacySettings
        read_only_fields = ["id"]
        fields = read_only_fields + [
            "publication_status",
            "profile_picture",
            "skills",
            "mobile_phone",
            "email",
            "socials",
        ]


class UserSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserSettings
        exclude = ("user",)


@extend_schema_serializer(exclude_fields=("roles",))
@auto_translated
class UserSerializer(
    ModulesSerializers,
    SimilaritySerializers,
    PrivacySerializer,
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_forbid_fields: list[str] = [
        "description",
        "short_description",
        "job",
    ]

    sdgs = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=17),
        required=False,
    )
    roles = serializers.SlugRelatedField(
        many=True,
        queryset=Group.objects.all(),
        slug_field="name",
        required=False,
        source="groups",
    )
    roles_to_add = serializers.SlugRelatedField(
        many=True,
        write_only=True,
        queryset=Group.objects.all(),
        slug_field="name",
        required=False,
        source="groups",
    )
    roles_to_remove = serializers.SlugRelatedField(
        many=True,
        write_only=True,
        queryset=Group.objects.all(),
        slug_field="name",
        required=False,
        source="groups",
    )

    # Read only fields
    permissions = serializers.SerializerMethodField()

    # Privacy protected fields
    email = PrivacySettingProtectedEmailField(
        privacy_field="email", required=False, allow_blank=True
    )
    personal_email = PrivacySettingProtectedEmailField(
        privacy_field="email", required=False, allow_blank=True
    )
    profile_picture = PrivacySettingProtectedMethodField(
        privacy_field="profile_picture"
    )

    mobile_phone = PrivacySettingProtectedCharField(
        privacy_field="mobile_phone", required=False, allow_blank=True
    )
    facebook = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    linkedin = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    medium = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    website = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    skype = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    landline_phone = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )
    twitter = PrivacySettingProtectedCharField(
        privacy_field="socials", required=False, allow_blank=True
    )

    researcher = ResearcherSerializerLight(
        read_only=True, required=False, allow_null=True, excludes_fields=["user"]
    )

    # Write only profile picture fields
    profile_picture_file = serializers.ImageField(
        write_only=True, required=False, allow_null=True
    )
    profile_picture_scale_x = serializers.FloatField(
        write_only=True, required=False, allow_null=True
    )
    profile_picture_scale_y = serializers.FloatField(
        write_only=True, required=False, allow_null=True
    )
    profile_picture_left = serializers.FloatField(
        write_only=True, required=False, allow_null=True
    )
    profile_picture_top = serializers.FloatField(
        write_only=True, required=False, allow_null=True
    )
    profile_picture_natural_ratio = serializers.FloatField(
        write_only=True, required=False, allow_null=True
    )

    settings = UserSettingsSerializer(allow_null=True)

    class Meta:
        model = ProjectUser
        read_only_fields = [
            "id",
            "slug",
            "created_at",
            "researcher",
            "modules",
        ]
        fields = read_only_fields + [
            "roles",
            "roles_to_add",
            "roles_to_remove",
            "permissions",
            "is_superuser",
            "profile_picture",
            "id",
            "language",
            "onboarding_status",
            "signed_terms_and_conditions",
            "keycloak_id",
            "people_id",
            "email",
            "given_name",
            "family_name",
            "birthdate",
            "pronouns",
            "short_description",
            "description",
            "location",
            "job",
            "mobile_phone",
            "personal_email",
            "sdgs",
            "facebook",
            "linkedin",
            "medium",
            "website",
            "skype",
            "landline_phone",
            "twitter",
            "profile_picture_file",
            "profile_picture_scale_x",
            "profile_picture_scale_y",
            "profile_picture_left",
            "profile_picture_top",
            "profile_picture_natural_ratio",
            "settings",
        ]

    def _validate_role(
        self,
        group: Group,
        request_user: ProjectUser,
        instance: HasPermissionsSetup | None = None,
    ):
        instance = instance or get_instance_from_group(group)
        if not instance or (
            isinstance(instance, Project) and group.people_groups.exists()
        ):
            raise UserRoleAssignmentError(group.name)
        content_type = ContentType.objects.get_for_model(instance)
        if not any(
            [
                request_user.has_perm(
                    f"{content_type.app_label}.change_{content_type.model}"
                ),
                request_user.has_perm(
                    f"{content_type.app_label}.change_{content_type.model}",
                    instance,
                ),
                *[
                    request_user.has_perm(
                        f"organizations.change_{content_type.model}",
                        organization,
                    )
                    for organization in instance.get_related_organizations()
                ],
            ]
        ):
            raise UserRolePermissionDeniedError(group.name)

    def validate_roles(self, groups: list[Group]) -> list[Group]:
        request = self.context.get("request")
        user = request.user
        groups_to_add = (
            [group for group in groups if group not in self.instance.groups.all()]
            if self.instance
            else groups
        )
        groups_to_remove = (
            [group for group in self.instance.groups.all() if group not in groups]
            if self.instance
            else []
        )
        additional_groups_to_add = []
        additional_groups_to_remove = []
        for group in groups_to_add:
            instance = get_instance_from_group(group)
            self._validate_role(group, user, instance)
            if isinstance(instance, PeopleGroup):
                group_projects = Project.objects.filter(groups__people_groups=instance)
                group_projects_roles = Group.objects.filter(
                    projects__in=group_projects, people_groups=instance
                ).distinct()
                additional_groups_to_add += list(group_projects_roles)
            if self.instance and isinstance(instance, Organization):
                self.instance.add_to_keycloak_group(instance)
        for group in groups_to_remove:
            instance = get_instance_from_group(group)
            self._validate_role(group, user, instance)
            if isinstance(instance, PeopleGroup):
                group_projects = Project.objects.filter(groups__people_groups=instance)
                group_projects_roles = Group.objects.filter(
                    projects__in=group_projects, people_groups=instance
                ).distinct()
                additional_groups_to_remove += list(group_projects_roles)
            if (
                self.instance
                and isinstance(instance, Organization)
                and (
                    not self.instance.groups.filter(organizations=instance)
                    .exclude(id=group.id)
                    .exists()
                )
            ):
                self.instance.remove_from_keycloak_group(instance)
        default_group = get_default_group()
        if default_group not in groups:
            groups.append(default_group)
        return list(
            {
                group
                for group in groups + additional_groups_to_add
                if group not in additional_groups_to_remove
            }
        )

    def _is_ownuser(self, user: ProjectUser) -> bool:
        request = self.context.get("request")
        return bool(request and request.user.pk == user.pk)

    def get_permissions(self, user: ProjectUser) -> list[str]:
        if not self._is_ownuser(user):
            return []
        return user.get_instance_permissions_representations()

    def get_settings(self, user: ProjectUser):
        if self._is_ownuser(user):
            with suppress(ProjectUser.settings.RelatedObjectDoesNotExist):
                return UserSettingsSerializer(user.settings).data
        return None

    def get_profile_picture(self, user: ProjectUser) -> dict | None:
        if user.profile_picture is None:
            return None
        return ImageSerializer(user.profile_picture).data

    def _update_or_create_settings(self, instance: ProjectUser, settings: dict | None):
        if not settings:
            return
        UserSettings.objects.update_or_create(user=instance, defaults=settings)

    def create(self, validated_data):
        profile_picture = {
            field: validated_data.pop(f"profile_picture_{field}", None)
            for field in [
                "file",
                "scale_x",
                "scale_y",
                "left",
                "top",
                "natural_ratio",
            ]
        }
        settings = validated_data.pop("settings", None)
        instance = super().create(validated_data)
        if profile_picture["file"]:
            image = Image(
                name=profile_picture["file"].name,
                owner=instance,
                **profile_picture,
            )
            upload_to = f"account/profile/{uuid.uuid4()}#{image.name}"
            image._upload_to = lambda _, __: upload_to
            image.save()
            instance.profile_picture = image
            instance.save()

        self._update_or_create_settings(instance, settings)
        return instance

    def update(self, instance, validated_data):
        settings = validated_data.pop("settings", None)
        instance = super().update(instance, validated_data)
        self._update_or_create_settings(instance, settings)
        return instance

    def to_internal_value(self, data):
        """
        Overriding this method to handle roles_to_add and roles_to_remove.

        Because UserViewSet needs to handle formdata and json, we use a custom parser
        located in apps/accounts/parsers.py. Otherwise this method would cause an
        error when trying to process data from a formdata.
        """

        # Put the profile_picture_file in the data dict
        data["profile_picture_file"] = data.pop("profile_picture_file", [None])[0]

        # Handle roles_to_add and roles_to_remove
        groups_to_add = data.pop("roles_to_add", [])
        groups_to_remove = data.pop("roles_to_remove", [])
        if self.instance:
            groups = self.instance.groups.exclude(name__in=groups_to_remove)
            for group in groups_to_add:
                group = Group.objects.get(name=group)
                group_instance = get_instance_from_group(group)
                if group_instance:
                    groups = groups.exclude(
                        name__in=group_instance.groups.values_list("name", flat=True)
                    )
                groups = Group.objects.filter(
                    name__in=[
                        group.name,
                        *groups.values_list("name", flat=True),
                    ]
                )
            data["roles"] = groups
        else:
            data["roles"] = Group.objects.filter(name__in=groups_to_add)

        # Get default language from organization if not provided
        organization_groups = Group.objects.filter(
            organizations__isnull=False, name__in=groups_to_add
        )
        if organization_groups.exists() and "language" not in data:
            group = organization_groups.first()
            organization = group.organizations.first()
            data["language"] = organization.language

        return super().to_internal_value(data)

    @cached_property
    def _user_acces(self):
        request = self.context.get("request")
        if request:
            return set(request.user.get_user_queryset().values_list("pk", flat=True))
        return set()

    def to_representation(self, instance: ProjectUser):
        # TODO(remi): optimize this
        force_display = self.context.get("force_display", False)
        if force_display or instance.pk in self._user_acces:
            return super().to_representation(instance)

        return {
            **AnonymousUser.serialize(with_permissions=False),
            "current_org_role": None,
        }


@auto_translated
class UserLightSerializer(UserSerializer):
    current_org_role = serializers.CharField(required=False, read_only=True)

    class Meta(UserSerializer.Meta):
        read_only_fields = [
            "id",
            "slug",
            "keycloak_id",
            "people_id",
            "email",
            "given_name",
            "family_name",
            "pronouns",
            "job",
            "profile_picture",
            "current_org_role",
            "last_login",
            "created_at",
            "modules",
            "researcher",
        ]
        fields = read_only_fields
        # for light serializer, default is "skill/groups/mentor/mentoree"
        modules_keys = ("groups", "skills", "mentor", "mentoree")


@auto_translated
class UserLighterSerializer(UserLightSerializer):
    role = serializers.CharField(required=False, read_only=True)
    researcher = ResearcherSerializerSuperLight(
        read_only=True, required=False, allow_null=True, excludes_fields=["user"]
    )

    class Meta(UserLightSerializer.Meta):
        read_only_fields = [
            "id",
            "slug",
            "keycloak_id",
            "email",
            "given_name",
            "family_name",
            "pronouns",
            "job",
            "profile_picture",
            "role",
            "modules",
            "researcher",
        ]
        fields = read_only_fields
        # for lighter serializer, default is no modules
        modules_keys = ()


# OTHER


@auto_translated
class UserAdminListSerializer(UserSerializer):
    current_org_role = serializers.CharField(required=False, read_only=True)
    email_verified = serializers.BooleanField(required=False, read_only=True)

    class Meta(UserSerializer.Meta):
        model = ProjectUser
        read_only_fields = [
            "id",
            "slug",
            "keycloak_id",
            "email",
            "given_name",
            "family_name",
            "job",
            "current_org_role",
            "email_verified",
            "last_login",
            "created_at",
            "modules",
        ]
        fields = read_only_fields
        modules_keys = ("groups",)


@auto_translated
class PeopleGroupLocationSerializer(BaseLocationSerializer):
    people_group = serializers.PrimaryKeyRelatedField(
        required=False, queryset=PeopleGroup.objects.all()
    )

    class Meta(BaseLocationSerializer.Meta):
        model = PeopleGroupLocation
        fields = (*BaseLocationSerializer.Meta.fields, "people_group")


class PeopleGroupAddLocationsSerializer(serializers.Serializer):
    people_group = HiddenPrimaryKeyRelatedField(
        required=False, write_only=True, queryset=PeopleGroup.objects.all()
    )
    locations = PeopleGroupLocationSerializer(many=True)

    def create(self, validated_data):
        people_group = validated_data["people_group"]
        locations = validated_data["locations"]

        locations_objs = [
            PeopleGroupLocation(**datas, people_group=people_group)
            for datas in locations
        ]
        return PeopleGroupLocation.objects.bulk_create(locations_objs)


@auto_translated
class PeopleGroupSerializer(
    ModulesSerializers,
    SimilaritySerializers,
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_forbid_fields: list[str] = [
        "name",
        "description",
        "short_description",
    ]

    organization = serializers.SlugRelatedField(
        slug_field="code", queryset=Organization.objects.all()
    )
    hierarchy = serializers.SerializerMethodField()
    parent = serializers.PrimaryKeyRelatedField(
        queryset=PeopleGroup.objects.all(),
        required=False,
        allow_null=True,
        write_only=True,
    )
    header_image = ImageSerializer(read_only=True)
    logo_image = ImageSerializer(read_only=True)
    roles = serializers.SlugRelatedField(
        many=True, slug_field="name", read_only=True, source="groups"
    )
    tags = TagRelatedField(many=True, required=False)
    sdgs = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=17),
        required=False,
    )
    locations = PeopleGroupLocationSerializer(many=True, required=False)
    structure = StructureSerializer(read_only=True, required=False, allow_null=True)

    def get_hierarchy(self, obj: PeopleGroup) -> list[dict[str, str | int]]:
        request = self.context.get("request")
        groups_ids = request.user.get_people_group_queryset().values_list(
            "id", flat=True
        )
        hierarchy = []
        while obj.parent and not obj.parent.is_root:
            obj = obj.parent
            if obj.id in groups_ids:
                hierarchy.append(
                    PeopleGroupSuperLightSerializer(obj, context=self.context).data
                )
        return [{"order": i, **h} for i, h in enumerate(hierarchy[::-1])]

    def validate_organization(self, value):
        if self.instance and self.instance.organization != value:
            raise GroupOrganizationChangeError
        return value

    def run_validation(self, data=serializers.empty):
        if isinstance(data, dict):
            data = data.copy()
            if self.instance:
                data["parent"] = data.get("parent", self.instance.parent)
            else:
                data["parent"] = data.get("parent")

            if isinstance(data["parent"], PeopleGroup):
                data["parent"] = data["parent"].id

        return super().run_validation(data)

    def validate_parent(self, value):
        organization_code = (
            self.initial_data["organization"]
            if not self.instance
            else self.instance.organization.code
        )
        if (not value and not self.instance) or (
            not value and self.instance and not self.instance.is_root
        ):
            organization = get_object_or_404(Organization, code=organization_code)
            value = PeopleGroup.update_or_create_root(organization)
        if value and self.instance and self.instance.is_root is True:
            raise RootGroupParentError
        if not value and self.instance and self.instance.is_root is False:
            raise NonRootGroupParentError
        if value and value.organization.code != organization_code:
            raise ParentGroupOrganizationError
        parent = value
        while parent is not None:
            if self.instance == parent:
                raise GroupHierarchyLoopError
            parent = parent.parent
        return value

    def create(self, validated_data):
        locations = validated_data.pop("locations", [])

        people_group = super().create(validated_data)
        PeopleGroupAddLocationsSerializer().create(
            {"people_group": people_group, "locations": locations}
        )
        return people_group

    def update(self, instance, validated_data):
        validated_data.pop("locations", None)

        return super().update(instance, validated_data)

    class Meta:
        model = PeopleGroup
        read_only_fields = ["is_root", "slug", "modules", "structure"]
        fields = read_only_fields + [
            "id",
            "name",
            "description",
            "short_description",
            "email",
            "parent",
            "organization",
            "hierarchy",
            "header_image",
            "logo_image",
            "roles",
            "sdgs",
            "tags",
            "locations",
            "publication_status",
        ]


@auto_translated
class PeopleGroupLightSerializer(PeopleGroupSerializer):
    structure = StructureSuperLightSerializer(
        read_only=True, required=False, allow_null=True
    )

    class Meta(PeopleGroupSerializer.Meta):
        read_only_fields = [
            "organization",
            "is_root",
            "publication_status",
        ]
        fields = read_only_fields + [
            "id",
            "slug",
            "name",
            "description",
            "short_description",
            "email",
            "header_image",
            "roles",
            "modules",
            "structure",
        ]
        modules_keys = ("members", "subgroups")


@auto_translated
class PeopleGroupExtraLightSerializer(PeopleGroupLightSerializer):
    class Meta(PeopleGroupLightSerializer.Meta):
        fields = ("id", "slug", "name", "roles", "structure")
        modules_keys = ()


@auto_translated
class PeopleGroupSuperLightSerializer(PeopleGroupLightSerializer):
    organization = serializers.SlugRelatedField(read_only=True, slug_field="code")

    class Meta(PeopleGroupLightSerializer.Meta):
        read_only_fields = [
            "id",
            "slug",
            "name",
            "short_description",
            "organization",
        ]
        fields = read_only_fields


class PeopleGroupLocationSuperLightSerializer(PeopleGroupLocationSerializer):
    people_group = PeopleGroupSuperLightSerializer(read_only=True)


@auto_translated
class PeopleGroupHierarchySerializer(
    ModulesSerializers,
    serializers.ModelSerializer,
):
    children = serializers.SerializerMethodField()
    header_image = ImageSerializer(read_only=True)
    roles = serializers.SlugRelatedField(
        many=True, slug_field="name", read_only=True, source="groups"
    )
    hierarchy = serializers.SerializerMethodField()

    class Meta:
        model = PeopleGroup
        read_only_fields = [
            "id",
            "slug",
            "name",
            "short_description",
            "publication_status",
            "header_image",
            "hierarchy",
            "children",
            "roles",
            "modules",
        ]
        fields = read_only_fields
        # by default modules keys is empty
        modules_keys = ()

    def __init__(self, *ar, **kw):
        super().__init__(*ar, **kw)
        self.context.setdefault("depth", 0)

    def get_hierarchy(self, obj: PeopleGroup) -> list[dict[str, str | int]]:
        # add parent hierarchy only for first child
        if self.context.get("depth") != 0:
            return []

        parents = []
        while obj.parent:
            obj = obj.parent
            parents.append(obj)
        if not parents:
            return []

        # only check the parents visibility, not every group visible by the user
        request = self.context.get("request")
        groups_ids = set(
            request.user.get_people_group_queryset()
            .filter(id__in=[parent.id for parent in parents])
            .values_list("id", flat=True)
        )
        hierarchy = [
            PeopleGroupSuperLightSerializer(parent, context=self.context).data
            for parent in parents
            if parent.id in groups_ids
        ]
        return [{"order": i, **h} for i, h in enumerate(hierarchy[::-1])]

    def get_children(self, people_group: PeopleGroup) -> list[dict[str, str | int]]:
        context = self.context
        request = context.get("request")
        mapping = context.get("mapping")

        depth = request.query_params.get("depth")
        if depth is not None and int(depth) <= context.get("depth"):
            return []

        if not mapping:
            base_queryset = (
                request.user.get_people_group_queryset()
                .filter(organization=people_group.organization)
                .select_related("header_image")
            )
            mapping = {group.id: group for group in base_queryset}
            context["mapping"] = mapping
        children_ids = list(people_group.children.all().values_list("id", flat=True))
        if people_group.is_root:
            children_ids += list(
                PeopleGroup.objects.filter(
                    organization=people_group.organization,
                    parent__isnull=True,
                    is_root=False,
                ).values_list("id", flat=True)
            )
        children = [mapping.get(child) for child in children_ids if child in mapping]
        context = context.copy()
        context["depth"] += 1
        return PeopleGroupHierarchySerializer(children, many=True, context=context).data


class PeopleGroupAddTeamMembersSerializer(serializers.Serializer):
    people_group = HiddenPrimaryKeyRelatedField(
        required=False, write_only=True, queryset=PeopleGroup.objects.all()
    )
    leaders = UserMultipleIdRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=ProjectUser.objects.all(),
    )
    managers = UserMultipleIdRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=ProjectUser.objects.all(),
    )
    members = UserMultipleIdRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=ProjectUser.objects.all(),
    )

    def create(self, validated_data):
        people_group = validated_data["people_group"]
        for role in GroupData.people_group_roles():
            users = validated_data.get(role, [])
            group = getattr(people_group, f"get_{role}")()
            for user in users:
                user.groups.remove(*people_group.groups.filter(users=user))
                user.groups.add(group)
        people_group.set_role_groups_members()
        people_group.save()  # Trigger reindexing
        return validated_data


class PeopleGroupRemoveTeamMembersSerializer(serializers.Serializer):
    people_group = HiddenPrimaryKeyRelatedField(
        write_only=True, queryset=PeopleGroup.objects.all()
    )
    users = UserMultipleIdRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=ProjectUser.objects.all(),
    )

    def create(self, validated_data):
        people_group = validated_data["people_group"]
        users = validated_data.get("users", [])
        for user in users:
            user.groups.remove(*people_group.groups.filter(users=user))
        people_group.set_role_groups_members()
        people_group.save()  # Trigger reindexing
        return validated_data


class PeopleGroupAddFeaturedProjectsSerializer(serializers.Serializer):
    people_group = HiddenPrimaryKeyRelatedField(
        required=False, write_only=True, queryset=PeopleGroup.objects.all()
    )
    featured_projects = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=Project.objects.all(),
    )

    def validate_featured_projects(self, projects: list[Project]) -> list[Project]:
        request = self.context.get("request")
        if not all(request.user.can_see_project(project) for project in projects):
            raise FeaturedProjectPermissionDeniedError
        return projects

    def create(self, validated_data):
        people_group = validated_data["people_group"]
        projects = validated_data.get("featured_projects", [])
        people_group.featured_projects.add(*projects)
        return validated_data


class PeopleGroupRemoveFeaturedProjectsSerializer(serializers.Serializer):
    people_group = HiddenPrimaryKeyRelatedField(
        write_only=True, queryset=PeopleGroup.objects.all()
    )
    featured_projects = serializers.PrimaryKeyRelatedField(
        many=True,
        write_only=True,
        required=False,
        queryset=Project.objects.all(),
    )

    def create(self, validated_data):
        people_group = validated_data["people_group"]
        projects = validated_data.get("featured_projects", [])
        people_group.featured_projects.remove(*projects)
        return validated_data


class EmptyPayloadResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()

    def update(self, instance, validated_data):
        pass

    def create(self, validated_data):
        pass


class CredentialsSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=255)
    password = serializers.CharField(max_length=255)


class AccessTokenSerializer(serializers.Serializer):
    access_token = serializers.CharField(max_length=2048)
    expires_in = serializers.IntegerField()
    refresh_expires_in = serializers.IntegerField()
    refresh_token = serializers.CharField(max_length=2048)
    token_type = serializers.CharField(max_length=255)
    session_state = serializers.CharField(max_length=255)
    scope = serializers.CharField(max_length=255)
