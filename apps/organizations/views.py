import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import (
    IsAuthenticated,
    IsAuthenticatedOrReadOnly,
)
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import PeopleGroup, PeopleGroupLocation
from apps.accounts.permissions import HasBasePermission
from apps.accounts.serializers import (
    PeopleGroupHierarchySerializer,
    UserSerializer,
)
from apps.commons.cache import clear_cache_with_key, redis_cache_view
from apps.commons.filters import UnaccentSearchFilter
from apps.commons.permissions import IsOwner, ReadOnly, WillBeOwner
from apps.commons.utils import map_action_to_permission
from apps.commons.views import (
    CreateListDestroyViewSet,
    MultipleIDViewsetMixin,
    NestedOrganizationViewMixins,
    NestedUserViewMixins,
    QuerySerializersMixin,
)
from apps.files.models import Image
from apps.files.views import ImageStorageView
from apps.modules.group import PeopleGroupModules
from apps.newsfeed.models import EventLocation, NewsLocation
from apps.projects.models import Location, Project
from apps.projects.serializers import (
    GeneralLocationSerializer,
    ProjectLightSerializer,
)
from apps.projects.utils import annotate_queryset_location

from .exceptions import (
    MissingLifeStatusParameterError,
    MissingLockedStatusParameterError,
)
from .filters import OrganizationFilter, ProjectCategoryFilter, TemplateFilter
from .models import (
    CategoryFollow,
    Organization,
    ProjectCategory,
    Template,
    TermsAndConditions,
)
from .permissions import HasOrganizationPermission
from .serializers import (
    CategoryFollowSerializer,
    OrganizationAddFeaturedProjectsSerializer,
    OrganizationAddTeamMembersSerializer,
    OrganizationLightSerializer,
    OrganizationRemoveFeaturedProjectsSerializer,
    OrganizationRemoveTeamMembersSerializer,
    OrganizationSerializer,
    ProjectCategoryHierarchySerializer,
    ProjectCategoryLightSerializer,
    ProjectCategorySerializer,
    ProjectCategorySuperLightSerializer,
    TemplateSerializer,
    TermsAndConditionsSerializer,
)


class ProjectCategoryViewSet(
    NestedOrganizationViewMixins,
    MultipleIDViewsetMixin,
    QuerySerializersMixin,
    viewsets.ModelViewSet,
):
    serializer_class = ProjectCategorySerializer
    filterset_class = ProjectCategoryFilter
    lookup_field = "id"
    lookup_value_regex = "[^/]+"
    multiple_lookup_fields = [(ProjectCategory, "id")]
    query_serializers = {
        "light": ProjectCategoryLightSerializer,
        "superlight": ProjectCategorySuperLightSerializer,
    }

    def get_permissions(self):
        codename = map_action_to_permission(self.action, "projectcategory")
        if codename:
            self.permission_classes = [
                IsAuthenticatedOrReadOnly,
                ReadOnly
                | HasBasePermission(codename, "organizations")
                | HasOrganizationPermission(codename),
            ]
        return super().get_permissions()

    def get_queryset(self):
        return (
            ProjectCategory.objects.filter(
                is_root=False,
                organization__code=self.kwargs["organization_code"],
            )
            .select_related("organization")
            .prefetch_related("tags")
            .distinct()
        )

    def perform_create(self, serializer):
        serializer.save(organization=self.organization)

    @action(
        detail=True,
        methods=["GET"],
        url_path="hierarchy",
        permission_classes=[ReadOnly],
    )
    def hierarchy(self, request, *args, **kwargs):
        category = self.get_object()
        return Response(
            ProjectCategoryHierarchySerializer(
                category, context={"request": request}
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "life_status": {
                        "type": "string",
                        "enum": Project.LifeStatus.values,
                    }
                },
            }
        },
        responses={200: {"type": "object", "properties": {}}},
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="projects-life-status",
        url_name="projects-life-status",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("change_project", "projects")
            | HasOrganizationPermission("change_project"),
        ],
    )
    def projects_life_status(self, request, *args, **kwargs):
        category = self.get_object()
        value = request.data.get("life_status")
        if not value or value not in Project.LifeStatus.values:
            raise MissingLifeStatusParameterError
        category.projects.update(life_status=value)
        return Response(status=status.HTTP_200_OK)

    @extend_schema(
        request={
            "application/json": {
                "type": "object",
                "properties": {"is_locked": {"type": "boolean"}},
            }
        },
        responses={200: {"type": "object", "properties": {}}},
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="projects-locked-status",
        url_name="projects-locked-status",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("lock_project", "projects")
            | HasOrganizationPermission("lock_project"),
        ],
    )
    def projects_locked_status(self, request, *args, **kwargs):
        category = self.get_object()
        value = request.data.get("is_locked")
        if not value or not isinstance(value, bool):
            raise MissingLockedStatusParameterError
        category.projects.update(is_locked=value)
        return Response(status=status.HTTP_200_OK)


class CategoryFollowViewset(NestedUserViewMixins, CreateListDestroyViewSet):
    serializer_class = CategoryFollowSerializer
    filter_backends = [DjangoFilterBackend]
    lookup_field = "id"
    lookup_value_regex = "[0-9]+"

    def get_permissions(self):
        codename = map_action_to_permission(self.action, "categoryfollow")
        self.permission_classes = [
            IsAuthenticatedOrReadOnly,
            ReadOnly
            | IsOwner
            | WillBeOwner
            | HasBasePermission(codename, "organizations"),
        ]
        return super().get_permissions()

    def get_queryset(self) -> QuerySet[CategoryFollow]:
        return self.user.modules_by_user(self.request.user).follows_categories()

    def perform_create(self, serializer: CategoryFollowSerializer):
        serializer.save(follower=self.user)


class TemplateViewSet(NestedOrganizationViewMixins, viewsets.ModelViewSet):
    serializer_class = TemplateSerializer
    lookup_field = "id"
    lookup_value_regex = "[^/]+"
    filter_backends = [
        DjangoFilterBackend,
        UnaccentSearchFilter,
        OrderingFilter,
    ]
    ordering_fields = ("updated_at", "created_at", "title")
    ordering = ("-updated_at",)
    search_fields = (
        "name",
        "description",
        "categories__name",
        "categories__description",
        "project_tags__title",
        "project_tags__description",
    )
    filterset_class = TemplateFilter

    def get_queryset(self) -> QuerySet[Template]:
        return (
            self.organization.templates.all()
            .select_related("organization")
            .prefetch_related("project_tags")
        )

    def get_permissions(self):
        codename = map_action_to_permission(self.action, "template")
        if codename:
            self.permission_classes = [
                IsAuthenticatedOrReadOnly,
                ReadOnly
                | HasBasePermission(codename, "organizations")
                | HasOrganizationPermission(codename),
            ]
        return super().get_permissions()

    def perform_create(self, serializer):
        serializer.save(organization=self.organization)


class ProjectCategoryBackgroundView(MultipleIDViewsetMixin, ImageStorageView):
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        ReadOnly
        | IsOwner
        | HasBasePermission("change_projectcategory", "organizations")
        | HasOrganizationPermission("change_projectcategory"),
    ]
    multiple_lookup_fields = [(ProjectCategory, "category_id")]

    def get_queryset(self):
        if "category_id" in self.kwargs and "organization_code" in self.kwargs:
            return Image.objects.filter(
                project_category__id=self.kwargs["category_id"],
                project_category__organization__code=self.kwargs["organization_code"],
            )
        return Image.objects.none()

    @staticmethod
    def upload_to(instance, filename) -> str:
        return f"category/background/{uuid.uuid4()}#{instance.name}"

    def add_image_to_model(self, image):
        if "category_id" in self.kwargs and "organization_code" in self.kwargs:
            category = ProjectCategory.objects.get(
                id=self.kwargs["category_id"],
                organization__code=self.kwargs["organization_code"],
            )
            category.background_image = image
            category.save()
            return (
                f"/v1/organization/{self.kwargs['organization_code']}"
                f"/category/{self.kwargs['category_id']}/background/{image.id}"
            )
        return None


class OrganizationViewSet(viewsets.ModelViewSet):
    serializer_class = OrganizationSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = OrganizationFilter
    organization_code_lookup = "code"
    queryset = Organization.objects.all()
    lookup_field = "code"
    lookup_value_regex = "[a-zA-Z0-9_-]+"

    def get_permissions(self):
        codename = map_action_to_permission(self.action, "organization")
        if codename:
            self.permission_classes = [
                IsAuthenticatedOrReadOnly,
                ReadOnly
                | HasBasePermission(codename, "organizations")
                | HasOrganizationPermission(codename),
            ]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == "list":
            return OrganizationLightSerializer
        return self.serializer_class

    @method_decorator(
        redis_cache_view(
            "organizations_list_cache", settings.CACHE_ORGANIZATIONS_LIST_TTL
        )
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @method_decorator(clear_cache_with_key("organizations_list_cache"))
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    @extend_schema(
        request=OrganizationAddTeamMembersSerializer, responses=UserSerializer
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="member/add",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("change_organization", "organizations")
            | HasOrganizationPermission("change_organization"),
        ],
    )
    def add_member(self, request, *args, **kwargs):
        """Add users to the organization's group of the given name."""
        organization = self.get_object()
        serializer = OrganizationAddTeamMembersSerializer(
            data={"organization": organization.pk, **request.data}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=OrganizationRemoveTeamMembersSerializer,
        responses=UserSerializer,
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="member/remove",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("change_organization", "organizations")
            | HasOrganizationPermission("change_organization"),
        ],
    )
    def remove_member(self, request, *args, **kwargs):
        """Remove users from the organization's group of the given name."""
        organization = self.get_object()
        serializer = OrganizationRemoveTeamMembersSerializer(
            data={"organization": organization.pk, **request.data}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="depth",
                description="number of depths serializers",
                required=False,
                type=int,
                default=None,
            ),
            OpenApiParameter(
                name="parent",
                description="people group parents to serializer",
                required=False,
                type=int | str,
            ),
            *PeopleGroupModules.ApiParameter(),
        ],
        responses=PeopleGroupHierarchySerializer,
    )
    @action(
        detail=True,
        methods=["GET"],
        url_path="people-groups-hierarchy",
        url_name="people-groups-hierarchy",
        permission_classes=[ReadOnly],
    )
    def get_people_groups_hierarchy(self, request, *args, **kwargs):
        """Get the people groups hierarchy of the organization."""
        organization = self.get_object()

        # get root "organization" group if parent is not set
        if request.query_params.get("parent"):
            root_group = get_object_or_404(
                request.user.get_people_group_queryset()
                .filter(organization=organization)
                .slug_or_id(request.query_params.get("parent"))
            )
        else:
            root_group = PeopleGroup.update_or_create_root(organization)

        return Response(
            PeopleGroupHierarchySerializer(
                root_group, context={"request": request}
            ).data,
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=["GET"],
        url_path="categories-hierarchy",
        url_name="categories-hierarchy",
        permission_classes=[ReadOnly],
    )
    def get_project_categories_hierarchy(self, request, *args, **kwargs):
        """Get the people groups hierarchy of the organization."""
        organization = self.get_object()
        root_category = ProjectCategory.update_or_create_root(organization)
        return Response(
            ProjectCategoryHierarchySerializer(
                root_category, context={"request": request}
            ).data,
            status=status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=["GET"],
        url_path="root-category",
        url_name="root-category",
        permission_classes=[ReadOnly],
    )
    def get_root_project_category(self, request, *args, **kwargs):
        """Get the root project category of the organization."""
        organization = self.get_object()
        root_category = ProjectCategory.update_or_create_root(organization)
        return Response(
            ProjectCategoryLightSerializer(
                root_category, context={"request": request}
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=OrganizationAddFeaturedProjectsSerializer,
        responses=OrganizationSerializer,
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="featured-project/add",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("change_organization", "organizations")
            | HasOrganizationPermission("change_organization"),
        ],
    )
    @transaction.atomic
    def add_featured_project(self, request, *args, **kwargs):
        organization = self.get_object()
        serializer = OrganizationAddFeaturedProjectsSerializer(
            data={"organization": organization.pk, **request.data},
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=OrganizationRemoveFeaturedProjectsSerializer,
        responses=OrganizationSerializer,
    )
    @action(
        detail=True,
        methods=["POST"],
        url_path="featured-project/remove",
        permission_classes=[
            IsAuthenticated,
            HasBasePermission("change_organization", "organizations")
            | HasOrganizationPermission("change_organization"),
        ],
    )
    def remove_featured_project(self, request, *args, **kwargs):
        organization = self.get_object()
        serializer = OrganizationRemoveFeaturedProjectsSerializer(
            data={"organization": organization.pk, **request.data}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="limit",
                description="Number of results to return per page.",
                required=False,
                type=int,
            ),
            OpenApiParameter(
                name="offset",
                description="The initial index from which to return the results.",
                required=False,
                type=int,
            ),
        ]
    )
    @action(
        detail=True,
        methods=["GET"],
        url_path="featured-project",
        permission_classes=[ReadOnly],
    )
    def featured_project(self, request, *args, **kwargs):
        organization = self.get_object()
        queryset = (
            self.request.user.get_project_queryset()
            .filter(org_featured_projects=organization)
            .distinct()
            .prefetch_related("categories")
        )
        page = self.paginate_queryset(queryset)
        if page is not None:
            project_serializer = ProjectLightSerializer(
                page, context={"request": request}, many=True
            )
            return self.get_paginated_response(project_serializer.data)

        project_serializer = ProjectLightSerializer(
            queryset, context={"request": request}, many=True
        )
        return Response(project_serializer.data)


class OrganizationBannerView(ImageStorageView):
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        ReadOnly
        | IsOwner
        | HasBasePermission("change_organization", "organizations")
        | HasOrganizationPermission("change_organization"),
    ]

    def get_queryset(self):
        if "organization_code" in self.kwargs:
            return Image.objects.filter(
                organization_banner__code=self.kwargs["organization_code"]
            )
        return Image.objects.none()

    @staticmethod
    def upload_to(instance, filename) -> str:
        return f"organization/banner/{uuid.uuid4()}#{instance.name}"

    def add_image_to_model(self, image):
        if "organization_code" in self.kwargs:
            organization = Organization.objects.get(
                code=self.kwargs["organization_code"]
            )
            organization.banner_image = image
            organization.save()
            return (
                f"/v1/organization/{self.kwargs['organization_code']}/banner/{image.id}"
            )
        return None


class OrganizationLogoView(ImageStorageView):
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        ReadOnly
        | IsOwner
        | HasBasePermission("change_organization", "organizations")
        | HasOrganizationPermission("change_organization"),
    ]

    def get_queryset(self):
        if "organization_code" in self.kwargs:
            return Image.objects.filter(
                organization_logo__code=self.kwargs["organization_code"]
            )
        return Image.objects.none()

    def retrieve(self, request, *args, **kwargs):
        image = self.get_object()
        return redirect(image.file.url)

    @staticmethod
    def upload_to(instance, filename) -> str:
        return f"organization/logo/{uuid.uuid4()}#{instance.name}"

    def add_image_to_model(self, image):
        if "organization_code" in self.kwargs:
            organization = Organization.objects.get(
                code=self.kwargs["organization_code"]
            )
            organization.logo_image = image
            organization.save()
            return (
                f"/v1/organization/{self.kwargs['organization_code']}/logo/{image.id}"
            )
        return None


class OrganizationImagesView(ImageStorageView):
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        ReadOnly
        | IsOwner
        | HasBasePermission("change_organization", "organizations")
        | HasOrganizationPermission("change_organization"),
    ]

    def get_queryset(self):
        if "organization_code" in self.kwargs:
            qs = Image.objects.filter(
                organizations__code=self.kwargs["organization_code"]
            )
            # Retrieve images before the organization is posted
            if self.request.user.is_authenticated:
                qs = qs | Image.objects.filter(owner=self.request.user)
            return qs.distinct()
        return Image.objects.none()

    def retrieve(self, request, *args, **kwargs):
        image = self.get_object()
        return redirect(image.file.url)

    @staticmethod
    def upload_to(instance, filename) -> str:
        return f"organization/images/{uuid.uuid4()}#{instance.name}"

    def add_image_to_model(self, image):
        if "organization_code" in self.kwargs:
            organization = Organization.objects.get(
                code=self.kwargs["organization_code"]
            )
            organization.images.add(image)
            organization.save()
            return (
                f"/v1/organization/{self.kwargs['organization_code']}/image/{image.id}"
            )
        return None


class TemplateImagesView(MultipleIDViewsetMixin, ImageStorageView):
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        ReadOnly
        | IsOwner
        | HasBasePermission("change_template", "organizations")
        | HasOrganizationPermission("change_template"),
    ]

    def get_queryset(self):
        if "template_id" in self.kwargs and "organization_code" in self.kwargs:
            qs = Image.objects.filter(
                templates__id=self.kwargs["template_id"],
                templates__organization__code=self.kwargs["organization_code"],
            )
            # Retrieve images before the template is posted
            if self.request.user.is_authenticated:
                qs = qs | Image.objects.filter(owner=self.request.user)
            return qs.distinct()
        return Image.objects.none()

    @staticmethod
    def upload_to(instance, filename) -> str:
        return f"template/images/{uuid.uuid4()}#{instance.name}"

    def retrieve(self, request, *args, **kwargs):
        image = self.get_object()
        return redirect(image.file.url)

    def add_image_to_model(self, image, *args, **kwargs):
        template_id = self.kwargs["template_id"]
        # TODO(remi): when we create a new template, we don't have the template_id
        # so we send the new image with "-1" in template_id, we dont creae link
        # beetwen image and templates (other task), need to change that !
        if template_id != "-1":
            template = Template.objects.get(
                id=template_id,
                organization__code=self.kwargs["organization_code"],
            )
            template.images.add(image)
        return (
            f"/v1/organization/{self.kwargs['organization_code']}"
            f"/template/{self.kwargs['template_id']}/image/{image.id}"
        )


class TermsAndConditionsViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = TermsAndConditionsSerializer
    organization_code_lookup = "organization__code"
    lookup_field = "id"
    lookup_value_regex = "[^/]+"
    permission_classes = [
        IsAuthenticated,
        HasBasePermission("change_organization", "organizations")
        | HasOrganizationPermission("change_organization"),
    ]

    def get_queryset(self) -> QuerySet[TermsAndConditions]:
        if "organization_code" in self.kwargs:
            return TermsAndConditions.objects.filter(
                organization__code=self.kwargs["organization_code"]
            )
        return TermsAndConditions.objects.none()

    def perform_update(self, serializer: TermsAndConditionsSerializer):
        instance = self.get_object()
        if serializer.validated_data.get("content") != instance.content:
            serializer.save(version=instance.version + 1)


class AvailableLanguagesView(APIView):
    @extend_schema(responses={200: {"type": "array", "items": {"type": "dict"}}})
    def get(self, request):
        return Response(
            [{"code": code, "name": name} for code, name in settings.LANGUAGES],
            status=status.HTTP_200_OK,
        )


class GeneralLocationView(NestedOrganizationViewMixins, viewsets.GenericViewSet):
    http_method_names = ["get", "list"]

    def get_queryset_project(self) -> QuerySet[Location]:
        return self.request.user.get_project_related_queryset(Location.objects).filter(
            project__organizations__in=self.organizations
        )

    def get_queryset_groups(self) -> QuerySet[PeopleGroupLocation]:
        return self.request.user.get_people_group_related_queryset(
            PeopleGroupLocation.objects.filter(
                people_group__organization__in=self.organizations
            )
        )

    def get_queryset_news(self) -> QuerySet[NewsLocation]:
        return self.request.user.get_news_related_queryset(
            NewsLocation.objects.filter(news__organization__in=self.organizations)
        )

    def get_queryset_event(self) -> QuerySet[EventLocation]:
        return self.request.user.get_event_related_queryset(
            EventLocation.objects.filter(event__organization__in=self.organizations)
        )

    def list(self, request, *args, **kwargs):
        qs_project = self.get_queryset_project()
        qs_groups = self.get_queryset_groups()
        qs_news = self.get_queryset_news()
        qs_event = self.get_queryset_event()

        qs = annotate_queryset_location(qs_project, qs_groups, qs_news, qs_event)

        data = GeneralLocationSerializer(list(qs), many=True).data
        return Response(data, status=status.HTTP_200_OK)
