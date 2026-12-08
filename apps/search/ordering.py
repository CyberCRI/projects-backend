from collections.abc import Callable, Iterable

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
from django.db.models.expressions import Combinable, OrderBy
from django.db.models.functions import Coalesce, Concat, Lower
from rest_framework.exceptions import ValidationError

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


def get_sort_by(request) -> str:
    """Return the validated `sort_by` query parameter (default: relevance)."""
    sort_by = request.query_params.get(SORT_BY_PARAM) or RELEVANCE
    if sort_by not in SORT_BY_CHOICES:
        raise ValidationError(
            {
                SORT_BY_PARAM: [
                    f"Invalid value '{sort_by}', allowed values are: "
                    f"{', '.join(SORT_BY_CHOICES)}."
                ]
            }
        )
    return sort_by


def apply_search_sort(
    queryset: QuerySet[SearchObject],
    sort_by: str,
    tiebreakers: Iterable[str | OrderBy] = (),
) -> QuerySet[SearchObject]:
    """
    Order the SearchObject queryset by one of `SEARCH_SORTS`.

    A leading `-` means descending order. Objects without a value for the
    criterion (e.g. users when sorting by views) are always placed last,
    then ties are broken with `tiebreakers`.
    """
    if sort_by == RELEVANCE:
        return queryset
    descending = sort_by.startswith("-")
    key = sort_by.lstrip("-")
    if key not in SEARCH_SORTS:
        raise ValidationError({SORT_BY_PARAM: [f"Invalid value '{sort_by}'."]})
    value = F("sort_value")
    order = (
        value.desc(nulls_last=True) if descending else value.asc(nulls_last=True)
    )
    return queryset.annotate(sort_value=SEARCH_SORTS[key]()).order_by(
        order, *tiebreakers, "id"
    )
