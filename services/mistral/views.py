from typing import Iterable

from django.db.models import Model
from django.db.models.manager import BaseManager
from django_filters.rest_framework import DjangoFilterBackend, FilterSet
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
from apps.commons.filters import UnaccentSearchFilter
from apps.commons.permissions import ReadOnly
from apps.commons.views import (
    NestedOrganizationViewMixins,
    QuerySerializersMixin,
)
from apps.projects.filters import ProjectFilter
from apps.projects.serializers import ProjectLightSerializer
from apps.projects.views import ProjectViewSet
from services.crisalid.filters import DocumentFilter
from services.crisalid.models.document import Document, DocumentTypeCentralized
from services.crisalid.serializers import DocumentSerializer
from services.crisalid.views import AbstractDocumentViewSet

from .models import (
    GroupEmbedding,
    ProjectEmbedding,
)


class RecommendationsViewSet(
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
            .order_by("-score__score")
        )

        if self.request.user.is_anonymous:
            projects_qs = projects_qs.order_by("-score__score")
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
