from collections.abc import Callable

from django.db.models import (
    Case,
    CharField,
    Count,
    DateTimeField,
    F,
    FloatField,
    IntegerField,
    OuterRef,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.expressions import Combinable
from django.db.models.functions import Coalesce, Concat, Lower
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter

from apps.feedbacks.models import Follow
from services.mixpanel.models import MixpanelEvent

from .models import SearchObject

SORT_BY_PARAM = "sort_by"
RELEVANCE = "relevance"

_PROJECT = SearchObject.SearchObjectType.PROJECT
_PEOPLE_GROUP = SearchObject.SearchObjectType.PEOPLE_GROUP
_USER = SearchObject.SearchObjectType.USER


def _project_count(model) -> Combinable:
    """
    Number of `model` rows linked to the search object's project.

    Projects without any row get 0, other types get NULL so they are sorted last.
    """
    count = Subquery(
        model.objects.filter(project=OuterRef("project_id"))
        .order_by()
        .values("project")
        .annotate(count=Count("pk"))
        .values("count")[:1],
        output_field=IntegerField(),
    )
    return Case(
        When(type=_PROJECT, then=Coalesce(count, Value(0))),
        default=None,
        output_field=IntegerField(),
    )


def _created_at() -> Combinable:
    return Case(
        When(type=_PROJECT, then=F("project__created_at")),
        When(type=_PEOPLE_GROUP, then=F("people_group__created_at")),
        When(type=_USER, then=F("user__created_at")),
        default=None,
        output_field=DateTimeField(),
    )


def _updated_at() -> Combinable:
    # users have no `updated_at`, their last login is used instead (as for indexing)
    return Case(
        When(type=_PROJECT, then=F("project__updated_at")),
        When(type=_PEOPLE_GROUP, then=F("people_group__updated_at")),
        When(type=_USER, then=F("user__last_login")),
        default=None,
        output_field=DateTimeField(),
    )


def _popularity() -> Combinable:
    return Case(
        When(type=_PROJECT, then=F("project__score__score")),
        When(type=_USER, then=F("user__score__score")),
        default=None,
        output_field=FloatField(),
    )


def _name() -> Combinable:
    return Lower(
        Case(
            When(type=_PROJECT, then=F("project__title")),
            When(type=_PEOPLE_GROUP, then=F("people_group__name")),
            When(
                type=_USER,
                then=Concat(
                    F("user__family_name"),
                    Value(" "),
                    F("user__given_name"),
                    output_field=CharField(),
                ),
            ),
            default=None,
            output_field=CharField(),
        )
    )


SEARCH_SORTS: dict[str, Callable[[], Combinable]] = {
    "created_at": _created_at,
    "updated_at": _updated_at,
    "views": lambda: _project_count(MixpanelEvent),
    "follows": lambda: _project_count(Follow),
    "popularity": _popularity,
    "name": _name,
}

SORT_BY_CHOICES: tuple[str, ...] = (
    RELEVANCE,
    *(f"{prefix}{key}" for key in SEARCH_SORTS for prefix in ("", "-")),
)


class SearchOrderingFilter(OrderingFilter):
    """
    Order SearchObject querysets by one of `SEARCH_SORTS` (`sort_by` parameter).

    A leading `-` means descending order. Objects without a value for the
    criterion (e.g. users when sorting by views) are always placed last, then
    ties are broken by relevance when the queryset is annotated with it (search),
    else by the most recently updated objects. `relevance` (default) leaves the
    queryset untouched. Unlike `OrderingFilter`, an invalid value is rejected.
    """

    ordering_param = SORT_BY_PARAM
    ordering_description = (
        "Sort the results. A leading '-' means descending order. Results without "
        "a value for the criterion (e.g. users and groups for 'views') are placed "
        "last. Overrides `ordering`."
    )

    def get_ordering(self, request, queryset, view) -> str | None:
        """Return the validated criterion, None for relevance (default)."""
        sort_by = request.query_params.get(self.ordering_param) or RELEVANCE
        if sort_by not in SORT_BY_CHOICES:
            raise ValidationError(
                {
                    self.ordering_param: [
                        f"Invalid value '{sort_by}', allowed values are: "
                        f"{', '.join(SORT_BY_CHOICES)}."
                    ]
                }
            )
        return None if sort_by == RELEVANCE else sort_by

    def filter_queryset(
        self, request, queryset: QuerySet[SearchObject], view
    ) -> QuerySet[SearchObject]:
        sort_by = self.get_ordering(request, queryset, view)
        if sort_by is None:
            return queryset
        value = F("sort_value")
        if sort_by.startswith("-"):
            order = value.desc(nulls_last=True)
        else:
            order = value.asc(nulls_last=True)
        if "relevance" in queryset.query.annotations:
            tiebreaker = F("relevance").asc()
        else:
            tiebreaker = F("last_update").desc(nulls_last=True)
        return queryset.annotate(
            sort_value=SEARCH_SORTS[sort_by.lstrip("-")]()
        ).order_by(order, tiebreaker, "id")

    def get_schema_operation_parameters(self, view):
        parameters = super().get_schema_operation_parameters(view)
        parameters[0]["schema"]["enum"] = [
            choice for choice in SORT_BY_CHOICES if choice != RELEVANCE
        ]
        return parameters
