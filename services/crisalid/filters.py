from django.db.models import Q, QuerySet
from django_filters import rest_framework as filters

from apps.commons.filters import MultiValueCharFilter
from services.crisalid.models.award import Award, AwardContributor
from services.crisalid.models.document import Document
from services.crisalid.models.funding import Funding
from services.crisalid.models.journal import Journal
from services.crisalid.models.organization import AuthorityOrganization
from services.crisalid.models.patent import Patent, PatentContributor
from services.crisalid.models.researcher import Researcher
from services.crisalid.models.structure import (
    ResearcherStructure,
    Structure,
    StructureRelation,
)
from services.crisalid.models.teaching import Teaching


class DocumentFilter(filters.FilterSet):
    title = filters.CharFilter(lookup_expr="icontains")
    description = filters.CharFilter(lookup_expr="icontains")

    document_type = filters.MultipleChoiceFilter(
        choices=Document.DocumentType.choices,
    )

    publication_date = filters.DateFilter()
    publication_date_after = filters.DateFilter(
        field_name="publication_date",
        lookup_expr="gte",
    )
    publication_date_before = filters.DateFilter(
        field_name="publication_date",
        lookup_expr="lte",
    )

    contributors = filters.NumberFilter(
        field_name="contributors__id",
    )

    affiliations = filters.NumberFilter(
        field_name="affiliations__id",
    )

    domains = filters.NumberFilter(
        field_name="domains__id",
    )

    journals = filters.NumberFilter(
        field_name="journals__id",
    )

    class Meta:
        model = Document
        fields = []


class PatentFilter(filters.FilterSet):
    name = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by name",
    )

    description = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by description",
    )

    date = filters.DateFromToRangeFilter(label="Date period")

    class Meta:
        model = Patent
        fields = {
            "date": ["gte", "lte", "exact"],
            "name": ["icontains", "exact"],
            "description": ["icontains", "exact"],
        }


class PatentContributorFilter(filters.FilterSet):
    name = filters.CharFilter(
        lookup_expr="icontains", label="Search by name", field_name="patent__name"
    )

    description = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by description",
    )

    date = filters.DateFromToRangeFilter(label="Date period", field_name="patent__date")

    class Meta:
        model = PatentContributor
        fields = {}


class AwardContributorFilter(filters.FilterSet):
    name = filters.CharFilter(
        lookup_expr="icontains", label="Search by name", field_name="award__name"
    )

    description = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by description",
    )

    date = filters.DateFromToRangeFilter(label="Date period")

    class Meta:
        model = AwardContributor
        fields = {
            "date": ["gte", "lte", "exact"],
            "description": ["icontains", "exact"],
        }


class AwardFilter(filters.FilterSet):
    name = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by name",
    )

    description = filters.CharFilter(
        lookup_expr="icontains",
        label="Search by description",
    )

    class Meta:
        model = Award
        fields = {
            "name": ["icontains", "exact"],
            "description": ["icontains", "exact"],
        }


class FundingFilter(filters.FilterSet):
    name = filters.CharFilter(
        field_name="name",
        lookup_expr="icontains",
    )
    description = filters.CharFilter(
        field_name="description",
        lookup_expr="icontains",
    )

    # Currency
    currency = filters.ChoiceFilter(
        field_name="currency",
        choices=Funding.Currency.choices,
    )

    min_price = filters.NumberFilter(
        field_name="prices",
        lookup_expr="gte",
    )
    max_price = filters.NumberFilter(
        field_name="prices",
        lookup_expr="lte",
    )

    start_date = filters.DateFilter(
        field_name="start_date",
        lookup_expr="exact",
    )
    start_date_after = filters.DateFilter(
        field_name="start_date",
        lookup_expr="gte",
    )
    start_date_before = filters.DateFilter(
        field_name="start_date",
        lookup_expr="lte",
    )

    end_date = filters.DateFilter(
        field_name="end_date",
        lookup_expr="exact",
    )
    end_date_after = filters.DateFilter(
        field_name="end_date",
        lookup_expr="gte",
    )
    end_date_before = filters.DateFilter(
        field_name="end_date",
        lookup_expr="lte",
    )

    project = filters.NumberFilter(
        field_name="project__id",
    )

    researcher = filters.NumberFilter(
        field_name="researchers__id",
        distinct=True,
    )

    class Meta:
        model = Funding
        fields = []


class TeachingFilter(filters.FilterSet):
    name = filters.CharFilter(
        field_name="name",
        lookup_expr="icontains",
    )
    description = filters.CharFilter(
        field_name="description",
        lookup_expr="icontains",
    )
    spec = filters.CharFilter(
        field_name="spec",
        lookup_expr="icontains",
    )
    level = filters.CharFilter(
        field_name="level",
        lookup_expr="icontains",
    )

    researcher = filters.NumberFilter(
        field_name="researcher__id",
    )

    domain = filters.NumberFilter(
        field_name="domains__id",
        distinct=True,
    )

    min_domain_level = filters.NumberFilter(
        field_name="teaching_domains__level",
        lookup_expr="gte",
        distinct=True,
    )
    max_domain_level = filters.NumberFilter(
        field_name="teaching_domains__level",
        lookup_expr="lte",
        distinct=True,
    )

    class Meta:
        model = Teaching
        fields = []


class ResearcherStructureFilter(filters.FilterSet):
    structure = filters.NumberFilter(
        field_name="structure__id",
        lookup_expr="exact",
    )

    relation_type = filters.MultipleChoiceFilter(
        field_name="relation_type",
        choices=ResearcherStructure.RelationType.choices,
    )

    position_code = filters.MultipleChoiceFilter(
        field_name="position_code",
        choices=ResearcherStructure.PositionCode.choices,
    )

    class Meta:
        model = ResearcherStructure
        fields = [
            "structure",
            "relation_type",
            "position_code",
        ]


class StructureFilter(filters.FilterSet):
    generic_type = filters.MultipleChoiceFilter(
        choices=Structure.GenericType.choices,
    )
    main_mission = filters.MultipleChoiceFilter(
        choices=Structure.MissionType.choices,
    )

    name = filters.CharFilter(lookup_expr="icontains")
    acronym = filters.CharFilter(lookup_expr="icontains")
    national_type = filters.CharFilter(lookup_expr="iexact")
    external = filters.BooleanFilter()

    researcher = filters.NumberFilter(
        field_name="researchers__id",
        distinct=True,
    )

    class Meta:
        model = Structure
        fields = []


class StructureRelationFilter(filters.FilterSet):
    relation_type = filters.MultipleChoiceFilter(
        choices=StructureRelation.RelationType.choices,
    )
    position = filters.MultipleChoiceFilter(
        choices=StructureRelation.Position.choices,
    )

    structure = filters.NumberFilter(
        field_name="structure_id",
    )
    related_structure = filters.NumberFilter(
        field_name="related_structure_id",
    )

    class Meta:
        model = StructureRelation
        fields = []


class ResearcherFilter(filters.FilterSet):
    given_name = filters.CharFilter(lookup_expr="icontains")
    family_name = filters.CharFilter(lookup_expr="icontains")

    h_index = filters.NumberFilter()
    h_index_min = filters.NumberFilter(
        field_name="h_index",
        lookup_expr="gte",
    )
    h_index_max = filters.NumberFilter(
        field_name="h_index",
        lookup_expr="lte",
    )
    i10_index = filters.NumberFilter()
    i10_index_min = filters.NumberFilter(
        field_name="i10_index",
        lookup_expr="gte",
    )
    i10_index_max = filters.NumberFilter(
        field_name="i10_index",
        lookup_expr="lte",
    )

    structure = filters.NumberFilter(
        field_name="structures__id",
        distinct=True,
    )

    class Meta:
        model = Researcher
        fields = []


class StructureResearcherFilter(ResearcherFilter):
    position_code = filters.MultipleChoiceFilter(
        choices=ResearcherStructure.PositionCode.choices,
    )


class AuthorityOrganizationFilter(filters.FilterSet):
    type = filters.MultipleChoiceFilter(
        choices=AuthorityOrganization.OrganizationType.choices,
    )

    name = filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = AuthorityOrganization
        fields = []


class JournalFilter(filters.FilterSet):
    title = filters.CharFilter(lookup_expr="icontains")

    acronym = filters.CharFilter(
        method="filter_acronym",
    )

    def filter_acronym(self, queryset, name, value):
        return queryset.filter(acronym__icontains=[value])

    class Meta:
        model = Journal
        fields = []


class NumberInFilter(filters.BaseInFilter, filters.NumberFilter):
    """comma separated numbers (ids)"""


class ChoiceInFilter(filters.BaseInFilter, filters.ChoiceFilter):
    """comma separated choices"""


def expand_structures(structure_ids, include_self: bool = True) -> list[int]:
    """ids of the given structures (optional) and of all their descendants"""
    expanded = set()
    for structure in Structure.objects.filter(pk__in=structure_ids):
        if include_self:
            expanded.add(structure.pk)
        expanded.update(child.pk for child in structure.descendants())
    return list(expanded)


class _RelatedFilterSet(filters.FilterSet):
    """
    Base of the filtersets filtering a model through a related crisalid object.

    The `*_unaffected_types` are used by the search filters: the search objects
    of these types are kept whatever the filter (e.g. projects for a researcher
    filter).
    """

    @staticmethod
    def _apply(queryset: QuerySet, query: Q, unaffected_types) -> QuerySet:
        if unaffected_types:
            query |= Q(type__in=unaffected_types)
        return queryset.filter(query).distinct()

    def noop(self, queryset, name, value):
        # applied together with other values in `filter_queryset`
        return queryset


class ResearcherRelatedFilter(_RelatedFilterSet):
    """
    Filter profiles by their crisalid researcher.

    `researcher_prefix` is the path from the filtered model to the researcher.
    """

    researcher_prefix = "researcher__"
    researcher_unaffected_types: tuple = ()

    is_researcher = filters.BooleanFilter(method="filter_is_researcher")

    # current affiliations, applied together on the same affiliation
    research_structures = NumberInFilter(method="noop")
    research_structures_tree = NumberInFilter(method="noop")
    position_code = ChoiceInFilter(
        choices=ResearcherStructure.PositionCode.choices, method="noop"
    )
    relation_type = ChoiceInFilter(
        choices=ResearcherStructure.RelationType.choices, method="noop"
    )

    # domains, applied together on the same domain
    research_domains = NumberInFilter(method="noop")
    min_domain_level = filters.NumberFilter(method="noop")

    h_index_min = filters.NumberFilter(method="filter_researcher_lookup")
    h_index_max = filters.NumberFilter(method="filter_researcher_lookup")
    i10_index_min = filters.NumberFilter(method="filter_researcher_lookup")
    i10_index_max = filters.NumberFilter(method="filter_researcher_lookup")

    # publications, applied together on the same document
    has_publications = filters.BooleanFilter(method="filter_has_related")
    document_types = ChoiceInFilter(
        choices=Document.DocumentType.choices, method="noop"
    )
    published_after = filters.DateFilter(method="noop")
    published_before = filters.DateFilter(method="noop")

    has_patents = filters.BooleanFilter(method="filter_has_related")
    has_awards = filters.BooleanFilter(method="filter_has_related")
    has_fundings = filters.BooleanFilter(method="filter_has_related")
    has_teachings = filters.BooleanFilter(method="filter_has_related")

    RESEARCHER_LOOKUPS = {
        "h_index_min": "h_index__gte",
        "h_index_max": "h_index__lte",
        "i10_index_min": "i10_index__gte",
        "i10_index_max": "i10_index__lte",
    }
    HAS_RELATED_LOOKUPS = {
        "has_publications": "documents",
        "has_patents": "patents",
        "has_awards": "awards",
        "has_fundings": "fundings",
        "has_teachings": "teachings",
    }

    def apply_researcher_filter(self, queryset: QuerySet, query: Q) -> QuerySet:
        return self._apply(queryset, query, self.researcher_unaffected_types)

    def researcher_q(self, **lookups) -> Q:
        return Q(**{f"{self.researcher_prefix}{k}": v for k, v in lookups.items()})

    def filter_is_researcher(self, queryset, name, value):
        prefix = self.researcher_prefix.removesuffix("__")
        return self.apply_researcher_filter(
            queryset, Q(**{f"{prefix}__isnull": not value})
        )

    def filter_researcher_lookup(self, queryset, name, value):
        lookup = self.RESEARCHER_LOOKUPS[name]
        return self.apply_researcher_filter(
            queryset, self.researcher_q(**{lookup: value})
        )

    def filter_has_related(self, queryset, name, value):
        related = self.HAS_RELATED_LOOKUPS[name]
        return self.apply_researcher_filter(
            queryset, self.researcher_q(**{f"{related}__isnull": not value})
        )

    def _affiliation_query(self, data) -> Q | None:
        structures = set(data.get("research_structures") or [])
        if data.get("research_structures_tree"):
            structures.update(expand_structures(data["research_structures_tree"]))
            if not structures:
                # unknown structures
                return Q(pk__in=[])
        lookups = {}
        if structures:
            lookups["researcherstructure__structure_id__in"] = list(structures)
        if data.get("position_code"):
            lookups["researcherstructure__position_code__in"] = data["position_code"]
        if data.get("relation_type"):
            lookups["researcherstructure__relation_type__in"] = data["relation_type"]
        if not lookups:
            return None
        return self.researcher_q(**lookups) & ResearcherStructure.active_query(
            f"{self.researcher_prefix}researcherstructure__"
        )

    def _domain_query(self, data) -> Q | None:
        lookups = {}
        if data.get("research_domains"):
            lookups["researcher_domains__domain_id__in"] = data["research_domains"]
        if data.get("min_domain_level") is not None:
            lookups["researcher_domains__level__gte"] = data["min_domain_level"]
        return self.researcher_q(**lookups) if lookups else None

    def _document_query(self, data) -> Q | None:
        lookups = {}
        if data.get("document_types"):
            lookups["documents__document_type__in"] = data["document_types"]
        if data.get("published_after"):
            lookups["documents__publication_date__gte"] = data["published_after"]
        if data.get("published_before"):
            lookups["documents__publication_date__lte"] = data["published_before"]
        return self.researcher_q(**lookups) if lookups else None

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        data = self.form.cleaned_data
        for build_query in (
            self._affiliation_query,
            self._domain_query,
            self._document_query,
        ):
            query = build_query(data)
            if query is not None:
                queryset = self.apply_researcher_filter(queryset, query)
        return queryset


class StructureRelatedFilter(_RelatedFilterSet):
    """
    Filter groups by their crisalid structure.

    `structure_prefix` is the path from the filtered model to the structure.
    """

    structure_prefix = "structure__"
    structure_unaffected_types: tuple = ()

    SUPERVISION_POSITIONS = (
        StructureRelation.Position.MAIN_SUPERVISION,
        StructureRelation.Position.ASSOCIATED_SUPERVISION,
        StructureRelation.Position.PARTICIPATING_SUPERVISION,
    )

    is_structure = filters.BooleanFilter(method="filter_is_structure")
    structure_generic_type = ChoiceInFilter(
        choices=Structure.GenericType.choices, method="filter_structure_lookup"
    )
    structure_main_mission = ChoiceInFilter(
        choices=Structure.MissionType.choices, method="filter_structure_lookup"
    )
    structure_national_type = MultiValueCharFilter(method="filter_structure_lookup")
    structure_external = filters.BooleanFilter(method="filter_structure_lookup")
    structure_domains = NumberInFilter(method="filter_structure_lookup")
    structure_parent = NumberInFilter(method="filter_structure_parent")
    structure_supervised_by = NumberInFilter(method="filter_structure_supervised_by")

    STRUCTURE_LOOKUPS = {
        "structure_generic_type": "generic_type__in",
        "structure_main_mission": "main_mission__in",
        "structure_national_type": "national_type__in",
        "structure_external": "external",
        "structure_domains": "structure_domains__domain_id__in",
    }

    def apply_structure_filter(self, queryset: QuerySet, query: Q) -> QuerySet:
        return self._apply(queryset, query, self.structure_unaffected_types)

    def structure_q(self, **lookups) -> Q:
        return Q(**{f"{self.structure_prefix}{k}": v for k, v in lookups.items()})

    def filter_is_structure(self, queryset, name, value):
        prefix = self.structure_prefix.removesuffix("__")
        return self.apply_structure_filter(
            queryset, Q(**{f"{prefix}__isnull": not value})
        )

    def filter_structure_lookup(self, queryset, name, value):
        lookup = self.STRUCTURE_LOOKUPS[name]
        return self.apply_structure_filter(
            queryset, self.structure_q(**{lookup: value})
        )

    def filter_structure_parent(self, queryset, name, value):
        """groups of the structures below the given ones (any depth)"""
        descendants = expand_structures(value, include_self=False)
        return self.apply_structure_filter(
            queryset, self.structure_q(id__in=descendants)
        )

    def filter_structure_supervised_by(self, queryset, name, value):
        """groups of the structures currently supervised by the given ones"""
        query = self.structure_q(
            relations__related_structure_id__in=value,
            relations__position__in=self.SUPERVISION_POSITIONS,
        ) & StructureRelation.active_query(f"{self.structure_prefix}relations__")
        return self.apply_structure_filter(queryset, query)
