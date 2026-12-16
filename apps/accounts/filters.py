from django_filters import rest_framework as filters

from apps.commons.filters import MultiValueCharFilter
from services.crisalid.filters import ResearcherRelatedFilter, StructureRelatedFilter

from .models import PeopleGroup, ProjectUser


class PeopleGroupFilter(StructureRelatedFilter):
    organizations = MultiValueCharFilter(method="filter_organizations")
    type = MultiValueCharFilter(field_name="type", lookup_expr="in")
    is_root = filters.BooleanFilter(field_name="is_root")
    managed_groups = filters.BooleanFilter(method="filter_managed_groups")

    def filter_organizations(self, queryset, name, value):
        return queryset.filter(organization__code__in=value)

    def filter_managed_groups(self, queryset, name, value):
        """Keep only the groups the user can add to a project's team."""
        if not value:
            return queryset
        user = getattr(self.request, "user", None)
        if not user or user.is_anonymous:
            return queryset.none()
        return queryset.filter(id__in=user.get_managed_groups())

    class Meta:
        model = PeopleGroup
        fields = [
            "organizations",
            "type",
            "is_root",
            "managed_groups",
            *StructureRelatedFilter.base_filters,
        ]


class UserFilter(ResearcherRelatedFilter):
    organizations = MultiValueCharFilter(method="filter_organizations")
    current_org_pk = MultiValueCharFilter(method="filter_current_org_pk")
    current_org_role = MultiValueCharFilter(method="filter_current_org_role")
    can_mentor = filters.BooleanFilter(method="filter_can_mentor")
    needs_mentor = filters.BooleanFilter(method="filter_needs_mentor")
    can_mentor_on = MultiValueCharFilter(method="filter_can_mentor_on")
    needs_mentor_on = MultiValueCharFilter(method="filter_needs_mentor_on")

    def filter_organizations(self, queryset, name, value):
        return queryset.filter(groups__organizations__code__in=value).distinct()

    def filter_current_org_pk(self, queryset, name, value):
        return queryset.filter(groups__organizations__pk__in=value).distinct()

    def filter_current_org_role(self, queryset, name, value):
        """Filter users by role in the current organization."""
        if "current_org_pk" not in self.data:
            return queryset
        organization_pk = self.data["current_org_pk"]
        return queryset.filter(
            groups__name__in=[
                f"organization:#{organization_pk}:{role}" for role in value
            ]
        )

    def filter_can_mentor(self, queryset, name, value):
        return queryset.filter(skills__can_mentor=value).distinct()

    def filter_needs_mentor(self, queryset, name, value):
        return queryset.filter(skills__needs_mentor=value).distinct()

    def filter_can_mentor_on(self, queryset, name, value):
        return queryset.filter(
            skills__can_mentor=True, skills__tag__id__in=value
        ).distinct()

    def filter_needs_mentor_on(self, queryset, name, value):
        return queryset.filter(
            skills__needs_mentor=True, skills__tag__id__in=value
        ).distinct()

    class Meta:
        model = ProjectUser
        fields = [
            "organizations",
            "current_org_role",
            "can_mentor",
            "needs_mentor",
            "can_mentor_on",
            "needs_mentor_on",
            *ResearcherRelatedFilter.base_filters,
        ]
