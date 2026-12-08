from django.conf import settings
from django.db.models import BigIntegerField, F, Q, QuerySet
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter

from apps.commons.pagination import PageInfoLimitOffsetPagination
from apps.commons.utils import ArrayPosition
from apps.commons.views import ListViewSet, NestedOrganizationViewMixins

from .filters import SearchObjectFilter
from .interface import OpenSearchService
from .models import SearchObject
from .ordering import (
    RELEVANCE,
    SORT_BY_CHOICES,
    SORT_BY_PARAM,
    apply_search_sort,
    get_sort_by,
)
from .pagination import SearchPagination
from .serializers import SearchObjectSerializer

SEARCH_FIELDS = [
    # common
    "content^2",  # project + user + people_group + tag
    "email^2",  # user + people_group
    "members^2",  # project + people_group
    "title^4",  # project + tag
    # user
    "given_name^4",
    "family_name^4",
    "job^4",
    "personal_email^2",
    "skills^2",
    "people_groups^1",
    "projects^1",
    # project
    "purpose^4",
    "tags^3",
    "categories^1",
    # people_group
    "name^4",
    # tag
    "alternative_titles^2",
]


class SearchViewSet(NestedOrganizationViewMixins, ListViewSet):
    filterset_class = SearchObjectFilter
    serializer_class = SearchObjectSerializer
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    ordering_fields = ("type", "last_update")

    def get_queryset(self, order: bool = True) -> QuerySet[SearchObject]:
        oranization_modules = self.organization.modules_by_user(self.request.user)
        groups = oranization_modules.groups().exclude(is_root=True)
        projects = oranization_modules.projects()
        users = oranization_modules.users()

        queryset = (
            SearchObject.objects.filter(
                (
                    Q(type=SearchObject.SearchObjectType.PEOPLE_GROUP)
                    & Q(people_group__in=groups)
                )
                | (
                    Q(type=SearchObject.SearchObjectType.PROJECT)
                    & Q(project__in=projects)
                )
                | (Q(type=SearchObject.SearchObjectType.USER) & Q(user__in=users))
            )
            .select_related(
                "user__privacy_settings", "project__header_image", "people_group"
            )
            .prefetch_related("people_group__organization", "project__categories")
        )
        if order:
            return queryset.order_by(F("last_update").desc(nulls_last=True))
        return queryset

    def filter_queryset(self, queryset: QuerySet[SearchObject]) -> QuerySet:
        queryset = super().filter_queryset(queryset)
        # `sort_by` on the plain list (no search text): takes precedence over
        # `ordering`, ties are broken by the most recently updated objects.
        if self.action == "list" and SORT_BY_PARAM in self.request.query_params:
            queryset = apply_search_sort(
                queryset,
                get_sort_by(self.request),
                tiebreakers=[F("last_update").desc(nulls_last=True)],
            )
        return queryset

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name=SORT_BY_PARAM,
                description=(
                    "Sort the results. A leading '-' means descending order. "
                    "Results without a value for the criterion (e.g. users and "
                    "groups for 'views') are placed last. Overrides `ordering`."
                ),
                required=False,
                type=str,
                enum=[choice for choice in SORT_BY_CHOICES if choice != RELEVANCE],
            ),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def _opensearch(self, query: str, limit: int, offset: int, search_object_ids):
        indices = [
            f"{settings.OPENSEARCH_INDEX_PREFIX}-{index}"
            for index in (
                self.request.query_params.getlist("types")
                or ["project", "user", "people_group"]
            )
        ]
        return OpenSearchService.multi_match_prefix_search(
            indices=indices,
            fields=SEARCH_FIELDS,
            query=query,
            search_type=self.request.query_params.get("search_type", "most_fields"),
            limit=limit,
            offset=offset,
            fuzziness=self.request.query_params.get("fuzziness", 1),
            search_object_id=search_object_ids,
        )

    @extend_schema(
        responses=SearchObjectSerializer(many=True),
        filters=[SearchObjectFilter],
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
            OpenApiParameter(
                name="search_type",
                description="The type of multi_match search to perform: most_fields (default) or best_fields.",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="fuzziness",
                description="The level of tolerance for typos. Can be AUTO or a positive integer (default is 1).",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="types",
                description="The type of data to search",
                required=False,
                many=True,
                type=str,
                enum=("project", "user", "people_group"),
            ),
            OpenApiParameter(
                name=SORT_BY_PARAM,
                description=(
                    "Sort the results: 'relevance' (default) or a criterion, "
                    "a leading '-' meaning descending order. Results without a "
                    "value for the criterion (e.g. users and groups for 'views') "
                    "are placed last, ties are broken by relevance. When sorting "
                    "by a criterion, only the "
                    f"{settings.OPENSEARCH_SORTED_SEARCH_MAX_RESULTS} most relevant "
                    "matches are considered."
                ),
                required=False,
                type=str,
                enum=SORT_BY_CHOICES,
            ),
        ],
    )
    @action(detail=False, methods=["GET"], url_path="(?P<search>.+)")
    def search(self, request, *args, **kwargs):
        sort_by = get_sort_by(request)
        queryset = self.filter_queryset(self.get_queryset())

        # generate ids for opensearch
        search_objects_ids = list(queryset.values_list("id", flat=True))
        query = self.kwargs.get("search", "")

        if sort_by != RELEVANCE:
            return self._sorted_search(query, sort_by, search_objects_ids)

        # parsed and bounded (`max_limit`) like the paginated responses
        pagination = PageInfoLimitOffsetPagination()
        limit = pagination.get_limit(request)
        offset = pagination.get_offset(request)
        response = self._opensearch(query, limit, offset, search_objects_ids)
        search_objects_ids = [hit.search_object_id for hit in response.hits]

        # remove search id not hits in opensearch
        filtered_search_object = SearchObject.objects.filter(
            id__in=search_objects_ids
        ).select_related(
            "people_group__structure",
            "user__researcher",
        )

        # sort filtered_search_object by hits index
        ordered_search_objs = sorted(
            filtered_search_object,
            key=lambda obj: search_objects_ids.index(obj.id),
        )

        self.pagination_class = SearchPagination(response.hits.total.value)
        page = self.paginate_queryset(ordered_search_objs)
        serializer = self.get_serializer(page, many=True)
        return self.get_paginated_response(serializer.data)

    def _sorted_search(self, query: str, sort_by: str, search_objects_ids: "list[int]"):
        """
        Search sorted by another criterion than relevance.

        OpenSearch only selects the (most relevant) matches, the sorting and the
        pagination are done in the database.
        """
        response = self._opensearch(
            query,
            settings.OPENSEARCH_SORTED_SEARCH_MAX_RESULTS,
            0,
            search_objects_ids,
        )
        allowed_ids = set(search_objects_ids)
        hit_ids = list(
            dict.fromkeys(
                hit.search_object_id
                for hit in response.hits
                if hit.search_object_id in allowed_ids
            )
        )
        queryset = (
            SearchObject.objects.filter(id__in=hit_ids)
            .select_related(
                "user__privacy_settings",
                "user__researcher",
                "project__header_image",
                "people_group__structure",
            )
            .prefetch_related("people_group__organization", "project__categories")
        )
        if hit_ids:
            queryset = apply_search_sort(
                queryset.annotate(
                    relevance=ArrayPosition(
                        hit_ids, F("id"), base_field=BigIntegerField()
                    )
                ),
                sort_by,
                tiebreakers=["relevance"],
            )
        else:
            queryset = queryset.none()
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True)
        return self.get_paginated_response(serializer.data)
