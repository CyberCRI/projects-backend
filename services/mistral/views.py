from typing import Iterable

from django.conf import settings
from django.db.models import Model, QuerySet
from django.db.models.manager import BaseManager
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend, FilterSet
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.response import Response
from rest_framework.serializers import ModelSerializer
from rest_framework.viewsets import GenericViewSet

from apps.accounts.filters import PeopleGroupFilter, UserFilter
from apps.accounts.models import ProjectUser
from apps.accounts.serializers import PeopleGroupLightSerializer, UserLightSerializer
from apps.accounts.views import PeopleGroupViewSet, UserViewSet
from apps.commons.cache import redis_cache_viewset_method
from apps.commons.filters import UnaccentSearchFilter
from apps.commons.permissions import ReadOnly
from apps.commons.views import (
    MultipleIDViewsetMixin,
    NestedOrganizationViewMixins,
    QuerySerializersMixin,
)
from apps.projects.filters import ProjectFilter
from apps.projects.models import Project
from apps.projects.serializers import ProjectLightSerializer
from apps.projects.views import ProjectViewSet
from services.crisalid.filters import DocumentFilter
from services.crisalid.models.document import Document, DocumentTypeCentralized
from services.crisalid.serializers import DocumentSerializer
from services.crisalid.views import AbstractDocumentViewSet

from .models import (
    GroupEmbedding,
    ProjectEmbedding,
    UserEmbedding,
)


class RecommendationsViewset(
    NestedOrganizationViewMixins, MultipleIDViewsetMixin, GenericViewSet
):
    filter_backends = [DjangoFilterBackend]
    ordering_fields = []
    permission_classes = [ReadOnly]
    filterset_class = None
    multiple_lookup_fields = [(Project, "project_id")]
    queryset: QuerySet[Project | ProjectUser]
    serializer_class: ProjectLightSerializer | UserLightSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["request"] = self.request
        return context

    def _list(self, request, *args, **kwargs):
        """
        Redefinition of the ListModelMixin list method to allow for pagination.
        """
        queryset = self.filter_queryset(self.get_queryset())

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    def get_user_embedding(self, user: ProjectUser) -> list[float] | None:
        """
        Return the user's embedding.
        If the user is not authenticated, return None.
        If the embedding is None, create it and return it.
        """
        if user.is_authenticated:
            embedding, _ = UserEmbedding.objects.get_or_create(item=user)
            if embedding.embedding is None:
                embedding = embedding.vectorize()
            return embedding.embedding
        return None

    def get_project_embedding(self, project: Project) -> list[float] | None:
        """
        Return the project's embedding.
        If the embedding is None, create it and return it.
        """
        embedding, _ = ProjectEmbedding.objects.get_or_create(item=project)
        if embedding.embedding is None:
            embedding = embedding.vectorize()
        return embedding.embedding

    def get_queryset_for_project(
        self, project: Project
    ) -> QuerySet[Project | ProjectUser]:
        """
        Return the queryset of objects to recommend for a given project.
        """
        raise NotImplementedError

    def get_queryset_for_user(
        self, user: ProjectUser
    ) -> QuerySet[Project | ProjectUser]:
        """
        Return the queryset of objects to recommend for a given user.
        """
        raise NotImplementedError

    def get_queryset(self) -> QuerySet[Project | ProjectUser]:
        if "project_id" in self.kwargs:
            project = get_object_or_404(
                self.request.user.get_project_queryset(),
                id=self.kwargs["project_id"],
                organizations__in=self.organizations,
            )
            return self.get_queryset_for_project(project)
        return self.get_queryset_for_user(self.request.user)

    @redis_cache_viewset_method(
        "recommendations", settings.CACHE_RECOMMENDATION_POOL_TTL
    )
    def get_queryset_pool_ids(self, pool: int) -> list[str | int]:
        queryset = self.get_queryset()[:pool]
        return list(queryset.values_list("id", flat=True))

    @action(
        detail=False,
        methods=["GET"],
        url_path="project/(?P<project_id>[^/.]+)",
        url_name="for-project",
    )
    def project_recommendations(self, request, *args, **kwargs):
        """
        Get recommendations for a project.
        """
        return self._list(request, *args, **kwargs)

    @action(detail=False, methods=["GET"], url_path="user", url_name="for-user")
    def user_recommendations(self, request, *args, **kwargs):
        """
        Get recommendations for a user.
        """
        return self._list(request, *args, **kwargs)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="count",
                description="The number of results to return.",
                type=OpenApiTypes.INT,
                default=4,
            ),
            OpenApiParameter(
                name="pool",
                description="The number of results among which to choose the final results.",
                type=OpenApiTypes.INT,
                default=25,
            ),
        ]
    )
    @action(
        detail=False,
        methods=["GET"],
        url_path="project/(?P<project_id>[^/.]+)/random",
        url_name="random-for-project",
    )
    def random_project_recommendations(self, request, *args, **kwargs):
        """
        Get random recommendations for a project among a pool of recommendations.
        The `count` parameter specifies the number of results to return.
        The `pool` parameter specifies the number of results among which to choose the final results.
        """
        count = int(request.query_params.get("count", 4))
        pool = int(request.query_params.get("pool", 25))
        pool_ids = self.get_queryset_pool_ids(pool)
        queryset = self.queryset.filter(id__in=pool_ids).order_by("?")[:count]
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="count",
                description="The number of results to return.",
                type=OpenApiTypes.INT,
                default=4,
            ),
            OpenApiParameter(
                name="pool",
                description="The number of results among which to choose the final results.",
                type=OpenApiTypes.INT,
                default=25,
            ),
        ]
    )
    @action(
        detail=False,
        methods=["GET"],
        url_path="user/random",
        url_name="random-for-user",
    )
    def random_user_recommendations(self, request, *args, **kwargs):
        """
        Get random recommendations for a user among a pool of recommendations.
        The `count` parameter specifies the number of results to return.
        The `pool` parameter specifies the number of results among which to choose the final results.
        """
        count = int(request.query_params.get("count", 4))
        pool = int(request.query_params.get("pool", 25))
        pool_ids = self.get_queryset_pool_ids(pool)
        queryset = self.queryset.filter(id__in=pool_ids).order_by("?")[:count]
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)


class ProjectRecommendationsViewset(RecommendationsViewset):
    queryset = Project.objects.all()
    serializer_class = ProjectLightSerializer

    def get_queryset_for_project(self, project: Project) -> QuerySet[Project]:
        queryset = (
            self.request.user.get_project_queryset()
            .filter(
                organizations__in=self.organizations,
                score__activity__gte=0.37,  # 6 months of inactivity
            )
            .exclude(id=project.id)
            .prefetch_related("categories")
        )
        embedding = self.get_project_embedding(project)
        if embedding is not None and queryset.exists():
            return ProjectEmbedding.vector_search(embedding, queryset)
        return queryset.none()

    def get_queryset_for_user(self, user: ProjectUser) -> QuerySet[Project]:
        queryset = (
            user.get_project_queryset()
            .filter(
                organizations__in=self.organizations,
                score__activity__gte=0.37,  # 6 months of inactivity
            )
            .prefetch_related("categories")
        )
        embedding = self.get_user_embedding(user)
        if user.is_authenticated:
            queryset = queryset.exclude(groups__users__id=user.id)
        if embedding is not None and queryset.exists():
            return ProjectEmbedding.vector_search(embedding, queryset)
        return queryset.order_by("-score__score")


class UserRecommendationsViewset(RecommendationsViewset):
    queryset = ProjectUser.objects.all()
    serializer_class = UserLightSerializer

    def get_queryset_for_project(self, project: Project) -> QuerySet[ProjectUser]:
        queryset = (
            self.request.user.get_user_queryset()
            .filter(
                groups__organizations__in=self.organizations,
                score__activity__gte=0.1,  # 49 weeks of inactivity
            )
            .exclude(groups__projects__id=project.id)
            .select_related("privacy_settings")
        )
        embedding = self.get_project_embedding(project)
        if self.request.user.is_authenticated:
            queryset = queryset.exclude(id=self.request.user.id)
        if embedding is not None and queryset.exists():
            return UserEmbedding.vector_search(embedding, queryset)
        return queryset.none()

    def get_queryset_for_user(self, user: ProjectUser) -> QuerySet[ProjectUser]:
        queryset = (
            user.get_user_queryset()
            .filter(
                groups__organizations__in=self.organizations,
                score__activity__gte=0.1,  # 49 weeks of inactivity
            )
            .select_related("privacy_settings")
        )
        embedding = self.get_user_embedding(user)
        if user.is_authenticated:
            queryset = queryset.exclude(id=user.id)
        if embedding is not None and queryset.exists():
            return UserEmbedding.vector_search(embedding, queryset)
        return queryset.order_by("-score__score")


class RecommendationsViewSetV2(
    QuerySerializersMixin, NestedOrganizationViewMixins, GenericViewSet
):
    filter_backends = [DjangoFilterBackend]
    permission_classes = [ReadOnly]
    filterset_class = None

    ordering_fields = [
        "?",  # for random ordering
        *UserViewSet.ordering_fields,
        *ProjectViewSet.ordering_fields,
    ]

    @property
    def _threshold(self):
        """get queryparams threshold for similarity"""

        threshold = self.request.query_params.get("threshold", None)

        if threshold:
            return float(threshold)
        return None

    def _recommendations(
        self,
        queryset: BaseManager[Model],
        serializer_class: type[ModelSerializer],
        *,
        search_fields: Iterable[str] | None = None,
        query_filter: type[FilterSet] | None = None,
        # type from type[QuerySerializersMixin.query_serializers]
        query_serializers: dict[str, type[serializers.Serializer]] = None,
    ):

        if query_filter:
            filterset = query_filter(
                data=self.request.query_params,
                queryset=queryset,
                request=self.request,
            )
            if not filterset.is_valid():
                return Response(filterset.errors, status=400)
            queryset = filterset.qs

        if search_fields:
            self.search_fields = search_fields
            queryset = UnaccentSearchFilter().filter_queryset(
                self.request, queryset, self
            )

        queryset = OrderingFilter().filter_queryset(self.request, queryset, self)

        self.serializer_class = serializer_class
        self.query_serializers = query_serializers
        serializer_class = self.get_serializer_class()

        return self.get_paginated_response(
            serializer_class(
                self.paginate_queryset(queryset),
                many=True,
                context=self.get_serializer_context(),
            ).data
        )

    @action(
        detail=False,
        methods=["GET"],
        url_name="projects",
    )
    def projects(self, request, *args, **kwargs):
        projects_qs = (
            self.organization.modules_by_user(self.request.user)
            .projects()
            .filter(
                score__activity__gte=0.37,
            )
        )

        if self.request.user.is_anonymous:
            projects_qs.order_by("-score__score")
        elif self.request.user.is_researcher:
            projects_qs = self.request.user.researcher.similars(
                threshold=self._threshold,
                queryset=projects_qs,
                model_embedding=ProjectEmbedding,
            )
        else:
            projects_qs = self.request.user.similars(
                threshold=self._threshold,
                queryset=projects_qs,
                model_embedding=ProjectEmbedding,
            )

        query_serializers = ProjectViewSet.query_serializers
        search_fields = ProjectViewSet.search_fields
        return self._recommendations(
            projects_qs,
            ProjectLightSerializer,
            query_filter=ProjectFilter,
            search_fields=search_fields,
            query_serializers=query_serializers,
        )

    @action(
        detail=False,
        methods=["GET"],
        url_name="users",
    )
    def users(self, request, *args, **kwargs):
        users_qs = (
            self.organization.modules_by_user(self.request.user)
            .users()
            .filter(score__activity__gte=0.1)
        )

        if self.request.user.is_anonymous:
            users_qs = users_qs.order_by("-score__score")
        elif self.request.user.is_researcher:
            # find user similars by researcher similars
            users_qs = ProjectUser.objects.filter(
                researcher__pk__in=self.request.user.researcher.similars(
                    threshold=self._threshold,
                    queryset=self.organization.modules_by_user(
                        self.request.user
                    ).researcher(),
                )
            )
        else:
            users_qs = self.request.user.similars(
                threshold=self._threshold,
                queryset=users_qs,
            )

        search_fields = UserViewSet.search_fields
        query_serializers = UserViewSet.query_serializers
        return self._recommendations(
            users_qs,
            UserLightSerializer,
            query_filter=UserFilter,
            search_fields=search_fields,
            query_serializers=query_serializers,
        )

    @action(
        detail=False,
        methods=["GET"],
        url_name="groups",
    )
    def groups(self, request, *args, **kwargs):
        groups_qs = self.organization.modules_by_user(self.request.user).groups()

        if self.request.user.is_anonymous:
            groups_qs = groups_qs.none()
        elif self.request.user.is_researcher:
            groups_qs = self.request.user.researcher.similars(
                threshold=self._threshold,
                queryset=groups_qs,
                model_embedding=GroupEmbedding,
            )
        else:
            groups_qs = self.request.user.similars(
                threshold=self._threshold,
                queryset=groups_qs,
                model_embedding=GroupEmbedding,
            )

        query_serializers = PeopleGroupViewSet.query_serializers
        search_fields = PeopleGroupViewSet.search_fields
        return self._recommendations(
            groups_qs,
            PeopleGroupLightSerializer,
            query_filter=PeopleGroupFilter,
            search_fields=search_fields,
            query_serializers=query_serializers,
        )

    @action(
        detail=False,
        methods=["GET"],
        url_name="publications",
    )
    def publications(self, request, *args, **kwargs):
        """
        Get random recommendations for a project among a pool of recommendations.
        The `count` parameter specifies the number of results to return.
        The `pool` parameter specifies the number of results among which to choose the final results.
        """
        query_serializers = AbstractDocumentViewSet.query_serializers
        search_fields = AbstractDocumentViewSet.search_fields

        return self._recommendations(
            Document.objects.filter(
                contributors__in=self.organization.modules_by_user(
                    self.request.user
                ).researchers(),
                document_type__in=DocumentTypeCentralized.publications,
            ),
            DocumentSerializer,
            query_filter=DocumentFilter,
            search_fields=search_fields,
            query_serializers=query_serializers,
        )
