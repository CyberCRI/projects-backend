from functools import partial, wraps

from django.db.models import (
    BigIntegerField,
    Case,
    F,
    JSONField,
    Q,
    QuerySet,
    Value,
    When,
)
from django_filters import rest_framework as filters
from opensearchpy.helpers.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.filters import SearchFilter

from apps.accounts.models import PeopleGroup, PeopleGroupLocation
from apps.commons.filters import MultiValueCharFilter, UserMultipleIDFilter
from apps.commons.models import GroupData
from apps.commons.pagination import PageInfoLimitOffsetPagination
from apps.commons.utils import ArrayPosition, haversine_distance
from apps.organizations.utils import get_below_hierarchy_codes
from apps.projects.models import Location, Project
from services.crisalid.filters import ResearcherRelatedFilter, StructureRelatedFilter

from .interface import OpenSearchService
from .models import SearchObject


class AbstractOpensearch(SearchFilter):
    def __init__(
        self,
        index: str,
        fields: list[str] | None = None,
        highlight: list[str] | None = None,
        highlight_size: int = 150,
    ):

        self.index = index
        self.fields = fields
        self.highlight = highlight
        self.highlight_size = highlight_size

    @classmethod
    def prepare(cls, **kw):
        return wraps(cls)(partial(cls, **kw))

    def search(self, request) -> str:
        query = self.get_search_terms(request)
        if isinstance(query, list):
            query = " ".join(query)

        return query

    def opensearch(
        self, queryset: QuerySet, query: str, limit: int, offset: int
    ) -> Response:
        """method to return result from opensearch"""
        raise NotImplementedError

    def filter_queryset(self, request, queryset, view):
        search = self.search(request)
        if not search:
            return queryset

        # parsed and bounded (`max_limit`) like the paginated responses
        pagination = PageInfoLimitOffsetPagination()
        limit = pagination.get_limit(request)
        offset = pagination.get_offset(request)

        response = self.opensearch(queryset, search, limit, offset)

        ids = [hit.id for hit in response.hits]

        if not ids:
            return queryset.none()

        queryset = queryset.filter(id__in=ids).annotate(
            ordering=ArrayPosition(ids, F("id"), base_field=BigIntegerField())
        )
        if self.highlight:
            queryset = queryset.annotate(
                highlight=Case(
                    *[
                        When(
                            id=hit.id,
                            then=Value(
                                (
                                    hit.meta.highlight.to_dict()
                                    if hasattr(hit.meta, "highlight")
                                    else {}
                                ),
                                output_field=JSONField(),
                            ),
                        )
                        for hit in response.hits
                    ]
                )
            )
        return queryset.order_by("ordering")


class MultiMatchSearchFieldsFilter(AbstractOpensearch):
    def opensearch(
        self, queryset: QuerySet, query: str, limit: int, offset: int
    ) -> Response:
        return OpenSearchService.multi_match_search(
            indices=self.index,
            fields=self.fields,
            query=query,
            highlight=self.highlight,
            highlight_size=self.highlight_size,
            limit=limit,
            offset=offset,
            id=list(queryset.values_list("id", flat=True)),
        )


class MultiMatchPrefixSearchFieldsFilter(AbstractOpensearch):
    def opensearch(
        self, queryset: QuerySet, query: str, limit: int, offset: int
    ) -> Response:
        return OpenSearchService.multi_match_prefix_search(
            indices=self.index,
            fields=self.fields,
            query=query,
            highlight=self.highlight,
            highlight_size=self.highlight_size,
            limit=limit,
            offset=offset,
            id=list(queryset.values_list("id", flat=True)),
        )


class SearchObjectFilter(ResearcherRelatedFilter, StructureRelatedFilter):
    # researcher filters only apply to users, structure filters to groups
    researcher_prefix = "user__researcher__"
    researcher_unaffected_types = (
        SearchObject.SearchObjectType.PROJECT,
        SearchObject.SearchObjectType.PEOPLE_GROUP,
    )
    structure_prefix = "people_group__structure__"
    structure_unaffected_types = (
        SearchObject.SearchObjectType.PROJECT,
        SearchObject.SearchObjectType.USER,
    )

    # Shared filters
    types = MultiValueCharFilter(field_name="type", lookup_expr="in")
    organizations = MultiValueCharFilter(method="filter_organizations")
    sdgs = MultiValueCharFilter(method="filter_sdgs")
    # User filters
    skills = MultiValueCharFilter(method="filter_skills")
    can_mentor = filters.BooleanFilter(method="filter_can_mentor")
    needs_mentor = filters.BooleanFilter(method="filter_needs_mentor")
    can_mentor_on = MultiValueCharFilter(method="filter_can_mentor_on")
    needs_mentor_on = MultiValueCharFilter(method="filter_needs_mentor_on")
    # Project filters
    languages = MultiValueCharFilter(method="filter_languages")
    life_status = MultiValueCharFilter(method="filter_life_status")
    categories = MultiValueCharFilter(method="filter_categories")
    members = UserMultipleIDFilter(method="filter_members")
    tags = MultiValueCharFilter(method="filter_tags")

    exclude_projects = MultiValueCharFilter(method="filter_exclude_projects")
    exclude_projects_in_project = filters.CharFilter(
        method="filter_exclude_projects_in_project"
    )
    exclude_groups_in_project = filters.CharFilter(
        method="filter_exclude_groups_in_project"
    )
    exclude_users_in_project = filters.CharFilter(
        method="filter_exclude_users_in_project"
    )

    exclude_groups = MultiValueCharFilter(method="filter_exclude_groups")
    exclude_projects_in_group = filters.CharFilter(
        method="filter_exclude_projects_in_group"
    )
    exclude_groups_in_group = filters.CharFilter(
        method="filter_exclude_groups_in_group"
    )
    exclude_users_in_group = filters.CharFilter(method="filter_exclude_users_in_group")

    only_group_parent_child = filters.BooleanFilter(
        method="filter_only_group_parent_child"
    )

    group_childs = filters.CharFilter(method="filters_group_childs")

    managed_groups = filters.BooleanFilter(method="filter_managed_groups")

    in_my_groups = filters.BooleanFilter(method="filter_in_my_groups")

    # Date filters (inclusive, by day: YYYY-MM-DD)
    created_after = filters.DateFilter(method="filter_created_after")
    created_before = filters.DateFilter(method="filter_created_before")
    last_update_after = filters.DateFilter(
        field_name="last_update", lookup_expr="date__gte"
    )
    last_update_before = filters.DateFilter(
        field_name="last_update", lookup_expr="date__lte"
    )

    # Geo filter: `near=<lat>,<lng>` and `radius=<km>` (read by filter_near)
    near = filters.CharFilter(method="filter_near")
    radius = filters.NumberFilter(method="filter_radius")

    DEFAULT_RADIUS_KM = 10.0

    def filter_organizations(self, queryset, name, value):
        return queryset.filter(
            Q(project__organizations__code__in=get_below_hierarchy_codes(value))
            | Q(people_group__organization__code__in=value)
            | Q(user__groups__organizations__code__in=value)
        ).distinct()

    def filter_sdgs(self, queryset, name, value):
        return queryset.filter(
            Q(project__sdgs__overlap=value)
            | Q(people_group__sdgs__overlap=value)
            | Q(user__sdgs__overlap=value)
        ).distinct()

    def filter_skills(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(user__skills__tag__id__in=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_languages(self, queryset, name, value):
        # projects: content language, users: interface language
        unaffected_types = [SearchObject.SearchObjectType.PEOPLE_GROUP]
        return queryset.filter(
            Q(project__language__in=value)
            | Q(user__language__in=value)
            | Q(type__in=unaffected_types)
        ).distinct()

    def filter_life_status(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.USER,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(project__life_status__in=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_categories(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.USER,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(project__categories__id__in=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_members(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.USER,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(project__groups__users__id__in=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_tags(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.USER,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(project__tags__id__in=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_can_mentor(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(user__skills__can_mentor=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_needs_mentor(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(user__skills__needs_mentor=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_can_mentor_on(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(user__skills__can_mentor=True, user__skills__tag__id__in=value)
            | Q(type__in=unaffected_types)
        ).distinct()

    def filter_needs_mentor_on(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        return queryset.filter(
            Q(user__skills__needs_mentor=True, user__skills__tag__id__in=value)
            | Q(type__in=unaffected_types)
        ).distinct()

    # this is for projects

    def filter_exclude_projects(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PEOPLE_GROUP,
            SearchObject.SearchObjectType.USER,
        ]
        projects = Project.objects.slug_or_ids(value)
        return queryset.filter(
            ~Q(project__in=projects) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_projects_in_project(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PEOPLE_GROUP,
            SearchObject.SearchObjectType.USER,
        ]

        project = Project.objects.slug_or_id(value).first()
        if not project:
            return queryset
        linked = project.modules.linked_projects().values_list("project", flat=True)

        return queryset.filter(
            ~Q(project__in=linked) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_groups_in_project(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        project = Project.objects.slug_or_id(value).first()
        if not project:
            return queryset
        groups = project.modules.groups()

        return queryset.filter(
            ~Q(people_group__in=groups) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_users_in_project(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        project = Project.objects.slug_or_id(value).first()
        if not project:
            return queryset
        users = project.modules.members()

        return queryset.filter(
            ~Q(user__in=users) | Q(type__in=unaffected_types)
        ).distinct()

    # this is for groups

    def filter_exclude_groups(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        groups = PeopleGroup.objects.slug_or_ids(value)
        return queryset.filter(
            ~Q(people_group__in=groups) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_projects_in_group(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PEOPLE_GROUP,
            SearchObject.SearchObjectType.USER,
        ]

        group = PeopleGroup.objects.slug_or_id(value).first()
        if not group:
            return queryset
        featured_projects = group.modules.featured_projects()

        return queryset.filter(
            ~Q(project__in=featured_projects) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_groups_in_group(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        group = PeopleGroup.objects.slug_or_id(value).first()
        if not group:
            return queryset
        groups = group.modules.subgroups()

        return queryset.filter(
            ~Q(people_group__in=groups) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_exclude_users_in_group(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.PEOPLE_GROUP,
        ]
        group = PeopleGroup.objects.slug_or_id(value).first()
        if not group:
            return queryset
        users = group.modules.members()

        return queryset.filter(
            ~Q(user__in=users) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_only_group_parent_child(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        return queryset.filter(
            Q(people_group__parent__is_root=value) | Q(type__in=unaffected_types)
        ).distinct()

    def filters_group_childs(self, queryset, name, value):
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        group = PeopleGroup.objects.slug_or_id(value).first()
        if not group:
            return queryset
        subgroups = group.modules.subgroups()

        return queryset.filter(
            Q(people_group__in=subgroups) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_managed_groups(self, queryset, name, value):
        """Keep only the groups the user can add to a project's team."""
        if not value:
            return queryset
        unaffected_types = [
            SearchObject.SearchObjectType.PROJECT,
            SearchObject.SearchObjectType.USER,
        ]
        user = getattr(self.request, "user", None)
        if not user or user.is_anonymous:
            return queryset.filter(type__in=unaffected_types)
        groups = user.get_managed_groups()
        return queryset.filter(
            Q(people_group__in=groups) | Q(type__in=unaffected_types)
        ).distinct()

    def filter_in_my_groups(self, queryset, name, value):
        """
        Keep the groups the user is a member of, their other members and their
        projects (team or featured). Ignored for anonymous users.
        """
        user = getattr(self.request, "user", None)
        if not value or not user or user.is_anonymous:
            return queryset
        my_groups = PeopleGroup.objects.filter(
            groups__users=user, is_root=False
        ).distinct()
        member_roles = (
            GroupData.Role.LEADERS,
            GroupData.Role.MANAGERS,
            GroupData.Role.MEMBERS,
        )
        return queryset.filter(
            Q(
                type=SearchObject.SearchObjectType.PEOPLE_GROUP,
                people_group__in=my_groups,
            )
            | Q(
                type=SearchObject.SearchObjectType.PROJECT,
                project__groups__people_groups__in=my_groups,
            )
            | Q(
                type=SearchObject.SearchObjectType.PROJECT,
                project__people_groups__in=my_groups,
            )
            | (
                Q(
                    type=SearchObject.SearchObjectType.USER,
                    user__groups__people_groups__in=my_groups,
                    user__groups__data__role__in=member_roles,
                )
                & ~Q(user=user)
            )
        ).distinct()

    def _filter_created(self, queryset, lookup, value):
        return queryset.filter(
            Q(**{f"project__created_at__{lookup}": value})
            | Q(**{f"people_group__created_at__{lookup}": value})
            | Q(**{f"user__created_at__{lookup}": value})
        )

    def filter_created_after(self, queryset, name, value):
        return self._filter_created(queryset, "date__gte", value)

    def filter_created_before(self, queryset, name, value):
        return self._filter_created(queryset, "date__lte", value)

    @staticmethod
    def _parse_near(value: str) -> tuple[float, float]:
        try:
            lat, lng = (float(part) for part in value.split(","))
        except ValueError as err:
            raise ValidationError(
                {"near": "Expected '<latitude>,<longitude>', e.g. '48.8566,2.3522'."}
            ) from err
        if not -90 <= lat <= 90 or not -180 <= lng <= 180:
            raise ValidationError(
                {"near": "Latitude must be in [-90, 90], longitude in [-180, 180]."}
            )
        return lat, lng

    def filter_radius(self, queryset, name, value):
        # only used by filter_near
        return queryset

    def filter_near(self, queryset, name, value):
        """
        Keep projects and groups with at least one location within `radius` km
        of the `near` point. Users have no geocoded location: unaffected.
        """
        lat, lng = self._parse_near(value)
        radius = self.form.cleaned_data.get("radius")
        radius = self.DEFAULT_RADIUS_KM if radius is None else float(radius)
        if radius <= 0:
            raise ValidationError({"radius": "Must be greater than 0."})

        def within_radius(model, related_field: str):
            return (
                model.objects.annotate(distance=haversine_distance(lat, lng))
                .filter(distance__lte=radius)
                .values(related_field)
            )

        return queryset.filter(
            Q(project__in=within_radius(Location, "project_id"))
            | Q(people_group__in=within_radius(PeopleGroupLocation, "people_group_id"))
            | Q(type=SearchObject.SearchObjectType.USER)
        )

    class Meta:
        model = SearchObject
        fields = [
            "types",
            "organizations",
            "languages",
            "life_status",
            "categories",
            "members",
            "sdgs",
            "skills",
            "tags",
            "can_mentor",
            "needs_mentor",
            "can_mentor_on",
            "needs_mentor_on",
            "exclude_projects",
            "exclude_projects_in_project",
            "exclude_groups_in_project",
            "exclude_users_in_project",
            "exclude_groups",
            "exclude_projects_in_group",
            "exclude_groups_in_group",
            "exclude_users_in_group",
            "managed_groups",
            "in_my_groups",
            "created_after",
            "created_before",
            "last_update_after",
            "last_update_before",
            "near",
            "radius",
            *ResearcherRelatedFilter.base_filters,
            *StructureRelatedFilter.base_filters,
        ]
