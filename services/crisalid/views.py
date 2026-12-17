from collections import Counter
from http import HTTPMethod
from itertools import chain

from django.db.models import Count, Prefetch, QuerySet
from django.db.models.functions import ExtractYear
from django.http import JsonResponse
from django_filters.rest_framework import DjangoFilterBackend, FilterSet
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.response import Response
from rest_framework.serializers import BaseSerializer

from apps.accounts.views import UserViewSet
from apps.commons.filters import UnaccentSearchFilter
from apps.commons.views import (
    NestedOrganizationViewMixins,
    NestedPeopleGroupViewMixins,
    QuerySerializersMixin,
)
from services.crisalid.filters import (
    AuthorityOrganizationFilter,
    AwardContributorFilter,
    AwardFilter,
    FundingFilter,
    JournalFilter,
    PatentContributorFilter,
    PatentFilter,
    ResearcherStructureFilter,
    StructureFilter,
    StructureResearcherFilter,
    TeachingFilter,
)
from services.crisalid.models import (
    Document,
    DocumentContributor,
    DocumentTypeCentralized,
    Researcher,
    ResearcherIdentifier,
    ResearcherStructure,
    Structure,
)
from services.crisalid.models.award import Award
from services.crisalid.models.funding import Funding
from services.crisalid.models.patent import Patent
from services.crisalid.models.teaching import Teaching
from services.crisalid.relators import RolesChoices
from services.crisalid.serializers import (
    AwardContributorSerializer,
    AwardSerializer,
    AwardSerializerLight,
    AwardWithContributorSerializer,
    CitationSerializer,
    CollaborationSerializer,
    DocumentAnalyticsSerializer,
    DocumentLightSerializer,
    DocumentSerializer,
    FundingLightSerializer,
    FundingSerializer,
    PatentSerializer,
    PatentSerializerLight,
    PositionCodeSerializer,
    ResearcherSerializer,
    ResearcherStructureSerializer,
    StructureDomainSerializer,
    StructureLightSerializer,
    StructureResearcherSerializer,
    StructureSerializer,
    StructureSupervisionSerializer,
    TeachingLightSerializer,
    TeachingSerializer,
)
from services.crisalid.utils.ia import generate_bio_from_researcher
from services.crisalid.utils.views import NestedResearcherViewMixins

OPENAPI_PARAMTERS_DOCUMENTS = [
    OpenApiParameter(
        name="year",
        description="year of publications",
        required=False,
        type=int,
    ),
    OpenApiParameter(
        name="document_type",
        description="type of the documents",
        required=False,
        enum=Document.DocumentType,
    ),
    OpenApiParameter(
        name="roles",
        description="roles of researcher",
        required=False,
        enum=RolesChoices,
        many=True,
    ),
]


@extend_schema_view(
    list=extend_schema(
        description="return list of researcher documents",
        parameters=OPENAPI_PARAMTERS_DOCUMENTS,
    ),
    analytics=extend_schema(
        description="return analytics from documents (numbers of each document by year and number by document types)",
        parameters=OPENAPI_PARAMTERS_DOCUMENTS,
        examples=[
            OpenApiExample(
                "example",
                value={
                    "document_type": {
                        "BookChapter": 32,
                        "ConferenceArticle": 4,
                    },
                    "years": [
                        {"year": 2023, "total": 4},
                        {"year": 2022, "total": 2},
                        {"year": 1996, "total": 8},
                    ],
                    "roles": {"author": 43, "animator": 3},
                },
            )
        ],
    ),
)
class AbstractDocumentViewSet(QuerySerializersMixin, viewsets.ReadOnlyModelViewSet):
    """Abstract class to get documents info from documents types"""

    serializer_class = DocumentSerializer
    query_serializers = {"light": DocumentLightSerializer}

    filter_backends = [UnaccentSearchFilter, DjangoFilterBackend, OrderingFilter]
    search_fields = [
        "title",
        "description",
    ]

    def filter_roles(self, queryset, roles_enabled=True):
        # filter only by roles (author, co-authors ...ect)
        roles = self.request.query_params.getlist("roles")
        if roles and roles_enabled:
            queryset = queryset.filter(documentcontributor__roles__contains=roles)
        return queryset

    def filter_queryset(
        self,
        queryset,
        year_enabled=True,
        document_type_enabled=True,
        roles_enabled=True,
    ):
        qs = super().filter_queryset(queryset)
        year = self.request.query_params.get("year")
        if year and year_enabled:
            qs = qs.filter(publication_date__year=year)

        qs = self.filter_roles(qs, roles_enabled)

        # filter by pblication_type
        if "document_type" in self.request.query_params and document_type_enabled:
            document_type = self.request.query_params.get("document_type")
            qs = qs.filter(document_type=document_type)
        return qs

    def get_queryset(self) -> QuerySet[Document]:
        return (
            Document.objects.filter(document_type__in=self.document_types)
            .prefetch_related(
                "identifiers", "contributors__user", "contributors__identifiers"
            )
            .order_by("-publication_date")
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="similars")
    def similars(self, request, *args, **kwargs):
        """methods to return similars projects"""
        obj: Document = self.get_object()
        queryset = obj.modules_by_user(request.user).similars()

        queryset_page = self.paginate_queryset(queryset)
        data = self.serializer_class(
            queryset_page, many=True, context={"request": request}
        )
        return self.get_paginated_response(data.data)

    def get_analytics(self):
        qs = self.get_queryset()

        # get counted all document_types types
        # use only here the filter_queryset,
        # the next years values need to have all document_types (non filtered)

        # counted in SQL instead of loading one row per document
        document_types = Counter(
            dict(
                Document.objects.filter(
                    id__in=self.filter_queryset(qs, document_type_enabled=False)
                )
                .order_by("document_type")
                .values("document_type")
                .annotate(count=Count("id"))
                .values_list("document_type", "count")
            )
        )

        # order all buplications by years
        limit = self.request.query_params.get("limit")
        years = (
            self.filter_queryset(qs, document_type_enabled=False, year_enabled=False)
            .filter(publication_date__isnull=False)
            .annotate(year=ExtractYear("publication_date"))
            .values("year")
            .annotate(total=Count("id"))
            .order_by("-year")
            .values("total", "year")
        )
        if limit:
            years = years[: int(limit)]

        roles = Counter(
            chain.from_iterable(
                DocumentContributor.objects.filter(
                    document__in=self.filter_queryset(qs, roles_enabled=False)
                )
                .values_list("roles", flat=True)
                # stream rows instead of loading them all at once
                .iterator(chunk_size=2000)
            )
        )

        return document_types, years, roles

    @action(
        detail=False,
        methods=[HTTPMethod.GET],
        url_path="analytics",
        serializer_class=DocumentAnalyticsSerializer,
    )
    def analytics(self, request, *args, **kwargs):
        """methods to return analytics (how many documents/by year / by document_type) from researcher"""

        document_types, years, roles = self.get_analytics()

        return JsonResponse(
            self.serializer_class(
                {
                    "document_types": document_types,
                    "years": list(years),
                    "roles": roles,
                }
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="citations")
    def citations(self, request, *ar, **kw):
        """get all journals linked to a publications/conférence"""

        document: Document = self.get_object()
        journals_qs = document.modules_by_user(request.user).citations()
        queryset_page = self.paginate_queryset(journals_qs)
        data = CitationSerializer(
            queryset_page, many=True, context=self.get_serializer_context()
        )

        return self.get_paginated_response(data.data)


class DocumentViewSet(NestedOrganizationViewMixins, AbstractDocumentViewSet):
    """general viewset documents"""

    def get_queryset(self) -> QuerySet[Document]:
        return (
            Document.objects.all()
            .prefetch_related("identifiers", "contributors__user")
            .order_by("-publication_date")
        )


class AbstractGroupDocumentViewSet(
    NestedPeopleGroupViewMixins, AbstractDocumentViewSet
):
    def get_queryset(self):
        return getattr(
            self.people_group.modules_by_user(self.request.user), self.document_name
        )()


class AbstractResearcherDocumentViewSet(
    NestedOrganizationViewMixins,
    NestedResearcherViewMixins,
    AbstractDocumentViewSet,
):
    def filter_roles(self, queryset, roles_enabled=True):
        # filter only by roles (author, co-authors ...ect)
        roles = self.request.query_params.getlist("roles")
        if roles:
            queryset = queryset.filter(
                documentcontributor__roles__contains=roles,
                contributors=self.researcher,
            )
        return queryset

    def get_analytics(self):
        document_types, years, _ = super().get_analytics()
        qs = self.get_queryset()
        roles = Counter(
            chain.from_iterable(
                DocumentContributor.objects.filter(
                    document__in=self.filter_queryset(qs, roles_enabled=False),
                    researcher=self.researcher,
                )
                .values_list("roles", flat=True)
                # stream rows instead of loading them all at once
                .iterator(chunk_size=2000)
            )
        )

        return (document_types, years, roles)

    def get_queryset(self) -> QuerySet[Document]:
        return super().get_queryset().filter(contributors=self.researcher)


class GroupPublicationViewSet(AbstractGroupDocumentViewSet):
    document_name = "publications"
    document_types = DocumentTypeCentralized.publications


class GroupConferenceViewSet(AbstractGroupDocumentViewSet):
    document_name = "conferences"
    document_types = DocumentTypeCentralized.conferences


class PublicationViewSet(AbstractResearcherDocumentViewSet):
    document_types = DocumentTypeCentralized.publications


class ConferenceViewSet(AbstractResearcherDocumentViewSet):
    document_types = DocumentTypeCentralized.conferences


@extend_schema_view(
    list=extend_schema(
        description="return paginated list of researcher.",
        parameters=[
            OpenApiParameter(
                name="user_id",
                description="ProjectUser id",
                required=False,
                type=str,
            )
        ],
    ),
    search=extend_schema(
        description="return paginated object of researcher filtered by harvester type/values",
        examples=[
            OpenApiExample(
                name="idref",
                description="results with harvester=idref",
                value={
                    "443959954": {
                        "id": 33,
                        "display_name": "marty macfly",
                        "user": "...",
                    },
                    "945584949": {
                        "id": 42,
                        "display_name": "Hubert Bonisseur de La Bath",
                        "user": "...",
                    },
                },
            ),
            OpenApiExample(
                name="eppn",
                description="results with harvester=eppn",
                value={
                    "marty.macfly@sorbonne.fr": {
                        "id": 33,
                        "display_name": "marty macfly",
                        "user": "...",
                    },
                    "Hubert.BonisseurdeLaBath@dgse.fr": {
                        "id": 42,
                        "display_name": "Hubert Bonisseur de La Bath",
                        "user": "...",
                    },
                },
            ),
        ],
        parameters=[
            OpenApiParameter(
                name="harvester",
                description="harvester name",
                required=True,
                enum=ResearcherIdentifier.Harvester,
                examples=[
                    OpenApiExample("eppn", value="eppn"),
                    OpenApiExample("idref", value="idref"),
                ],
            ),
            OpenApiParameter(
                name="values",
                description="harvester value separate by comas.",
                required=True,
                type=str,
                examples=[
                    OpenApiExample(
                        "eppn",
                        value="marty.macfly@sorbonne.fr,Hubert.BonisseurdeLaBath@dgse.fr",
                    ),
                    OpenApiExample("idref", value="0984045,049585804,4559932"),
                ],
            ),
        ],
    ),
    affiliated=extend_schema(
        description="return affiliated list of researchers.",
        responses=ResearcherSerializer(many=True),
    ),
    similars=extend_schema(
        description="return similars list of researchers.",
        responses=ResearcherSerializer(many=True),
    ),
    bio_ia=extend_schema(
        description="return description generate by ia.",
        parameters=[
            OpenApiParameter(
                name="short",
                description="return a short description",
                required=False,
                type=bool,
            )
        ],
        responses=str,
    ),
    citations=extend_schema(
        description="return all journal citations where researcher is cited.",
        responses=CitationSerializer(many=True),
    ),
    patents=extend_schema(
        description="return patents of researcher",
        responses=PatentSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="name",
                description="search name of patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="description",
                description="search description of patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_after",
                description="date from patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_before",
                description="date from patent",
                required=False,
                type=str,
            ),
        ],
    ),
    awards=extend_schema(
        description="return awards of researcher",
        responses=AwardContributorSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="name",
                description="search name of awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="description",
                description="search description of awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_after",
                description="date from awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_before",
                description="date from awards",
                required=False,
                type=str,
            ),
        ],
    ),
    fundings=extend_schema(
        description="return fundings of researcher",
        responses=FundingLightSerializer(many=True),
    ),
    teachings=extend_schema(
        description="return teachings of researcher",
        responses=TeachingLightSerializer(many=True),
    ),
)
class ResearcherViewSet(NestedOrganizationViewMixins, viewsets.ReadOnlyModelViewSet):
    serializer_class = ResearcherSerializer
    filter_backends = (UnaccentSearchFilter, DjangoFilterBackend, OrderingFilter)
    filterset_fields = ("user_id", "id")
    search_fields = (
        "bio",
        "short_bio",
        # add related_name user_prefix
        *[f"user__{field}" for field in UserViewSet.search_fields],
    )

    def get_queryset(self):
        return self.request.user.get_user_related_queryset(
            Researcher.objects.filter(
                user__isnull=False,
                user__groups__organizations__in=(self.organization,),
            )
            .distinct()
            .prefetch_related("identifiers")
            .select_related("user")
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="search")
    def search(self, request, *args, **kwargs):
        """Method to search researchers by harvester type and multiple harvesters value"""
        qs = self.get_queryset()

        harvester = request.query_params.get("harvester")
        harvester_values = request.query_params.get("values").split(",")
        identifiers = [
            {"harvester": harvester, "value": value} for value in harvester_values
        ]
        qs = qs.from_identifiers(identifiers)

        queryset_page = self.paginate_queryset(qs)
        data = self.serializer_class(
            queryset_page, many=True, context={"request": request}
        ).data
        final = {}
        for user in data:
            for identifier in user["identifiers"]:
                if (
                    identifier["harvester"] == harvester
                    and identifier["value"] in harvester_values
                ):
                    final[identifier["value"]] = user

        return self.get_paginated_response(final)

    @extend_schema(
        description=(
            "List the HCERES position codes of researchers in structures "
            "(the `position_code` filter values), with their label translated "
            "in the request language."
        ),
        responses=PositionCodeSerializer(many=True),
    )
    @action(
        detail=False,
        methods=[HTTPMethod.GET],
        url_path="position-codes",
        pagination_class=None,
        filter_backends=[],
    )
    def position_codes(self, request, *args, **kwargs):
        data = [
            {"code": choice.value, "label": str(choice.label)}
            for choice in ResearcherStructure.PositionCode
        ]
        return Response(PositionCodeSerializer(data, many=True).data)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="affiliated")
    def affiliated(self, request, *args, **kwargs):
        """Method to return affiliated researchers"""
        researcher = self.get_object()

        qs = (
            researcher.modules_by_user(request.user, self.organization)
            .affiliated()
            .select_related("user")
        )
        data = self.get_serializer_class()(
            self.paginate_queryset(qs), context=self.get_serializer_context(), many=True
        ).data

        return self.get_paginated_response(data)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="similars")
    def similars(self, request, *args, **kwargs):
        """Method to return similars researchers"""
        researcher = self.get_object()

        qs = researcher.modules_by_user(request.user, self.organization).similars()
        data = self.get_serializer_class()(
            self.paginate_queryset(qs), context=self.get_serializer_context(), many=True
        ).data

        return self.get_paginated_response(data)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="bio-ia")
    def bio_ia(self, request, *args, **kwargs):
        """Method to return new generate bio ia from researcher"""
        researcher = self.get_object()
        infos = generate_bio_from_researcher(
            researcher,
        )
        if not infos:
            return Response(
                status=status.HTTP_400_BAD_REQUEST, data="Mistral apis return nothing"
            )

        if request.query_params.get("short", "").lower() == "true":
            return Response(data=infos.get("short"))

        return Response(
            data=infos.get("long"),
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="citations")
    def citations(self, request, *args, **kwargs):
        researcher = self.get_object()
        citations_qs = researcher.modules_by_user(
            request.user, self.organization
        ).citations()

        paginated_qs = self.paginate_queryset(citations_qs)

        return self.get_paginated_response(
            CitationSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="patents")
    def patents(self, request, *args, **kwargs):
        researcher = self.get_object()
        patents_qs = researcher.modules_by_user(
            request.user, self.organization
        ).patents()

        filterset = PatentContributorFilter(
            data=request.query_params,
            queryset=patents_qs,
            request=request,
        )
        if not filterset.is_valid():
            return Response(filterset.errors, status=400)

        patents_qs = OrderingFilter().filter_queryset(request, filterset.qs, self)

        paginated_qs = self.paginate_queryset(patents_qs)

        return self.get_paginated_response(
            PatentSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="awards")
    def awards(self, request, *args, **kwargs):
        researcher = self.get_object()
        awards_qs = researcher.modules_by_user(request.user, self.organization).awards()

        filterset = AwardContributorFilter(
            data=request.query_params,
            queryset=awards_qs,
            request=request,
        )
        if not filterset.is_valid():
            return Response(filterset.errors, status=400)

        awards_qs = OrderingFilter().filter_queryset(request, filterset.qs, self)

        paginated_qs = self.paginate_queryset(awards_qs)

        return self.get_paginated_response(
            AwardContributorSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="fundings")
    def fundings(self, request, *args, **kwargs):
        researcher = self.get_object()
        awards_qs = researcher.modules_by_user(
            request.user, self.organization
        ).fundings()

        filterset = FundingFilter(
            data=request.query_params,
            queryset=awards_qs,
            request=request,
        )
        if not filterset.is_valid():
            return Response(filterset.errors, status=400)

        awards_qs = OrderingFilter().filter_queryset(request, filterset.qs, self)

        paginated_qs = self.paginate_queryset(awards_qs)

        return self.get_paginated_response(
            FundingLightSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="teachings")
    def teachings(self, request, *args, **kwargs):
        researcher = self.get_object()
        awards_qs = researcher.modules_by_user(
            request.user, self.organization
        ).teachings()

        filterset = TeachingFilter(
            data=request.query_params,
            queryset=awards_qs,
            request=request,
        )
        if not filterset.is_valid():
            return Response(filterset.errors, status=400)

        awards_qs = OrderingFilter().filter_queryset(request, filterset.qs, self)

        paginated_qs = self.paginate_queryset(awards_qs)

        return self.get_paginated_response(
            TeachingLightSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="structures")
    def structures(self, request, *args, **kwargs):
        researcher = self.get_object()
        structures_qs = researcher.modules_by_user(
            request.user, self.organization
        ).structures()

        filterset = ResearcherStructureFilter(
            data=request.query_params,
            queryset=structures_qs,
            request=request,
        )
        if not filterset.is_valid():
            return Response(filterset.errors, status=400)

        structures_qs = OrderingFilter().filter_queryset(request, filterset.qs, self)

        paginated_qs = self.paginate_queryset(structures_qs)

        return self.get_paginated_response(
            ResearcherStructureSerializer(
                paginated_qs, many=True, context=self.get_serializer_context()
            ).data
        )


@extend_schema_view(
    list=extend_schema(
        description="get list of awards",
        responses=AwardSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="name",
                description="search name of awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="description",
                description="search description of awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_after",
                description="date from awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_before",
                description="date from awards",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="serializers",
                description="change serializer",
                required=False,
                type=str,
                enum=("light",),
            ),
        ],
    )
)
class AwardViewSet(
    NestedOrganizationViewMixins, QuerySerializersMixin, viewsets.ReadOnlyModelViewSet
):
    serializer_class = AwardSerializer
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = AwardFilter
    query_serializers = {"light": AwardSerializerLight}

    def get_queryset(self):
        researcher_qs = self.request.user.get_user_related_queryset(
            Researcher.objects.filter(
                user__isnull=False,
                user__groups__organizations__in=(self.organization,),
            )
        )

        return (
            Award.objects.filter(researchers__in=researcher_qs)
            .prefetch_related(Prefetch("researchers", queryset=researcher_qs))
            .distinct()
        )


@extend_schema_view(
    list=extend_schema(
        description="get list of patents",
        responses=PatentSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="name",
                description="search name of patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="description",
                description="search description of patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_after",
                description="date from patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="date_before",
                description="date from patent",
                required=False,
                type=str,
            ),
            OpenApiParameter(
                name="serializers",
                description="change serializer",
                required=False,
                type=str,
                enum=("light",),
            ),
        ],
    )
)
class PatentViewSet(
    NestedOrganizationViewMixins, QuerySerializersMixin, viewsets.ReadOnlyModelViewSet
):
    serializer_class = PatentSerializer
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = PatentFilter
    query_serializers = {"light": PatentSerializerLight}
    ordering_fields = ("date",)

    def get_queryset(self):
        researcher_qs = self.request.user.get_user_related_queryset(
            Researcher.objects.filter(
                user__isnull=False,
                user__groups__organizations__in=(self.organization,),
            )
        )

        return (
            Patent.objects.filter(researchers__in=researcher_qs)
            .prefetch_related(Prefetch("researchers", queryset=researcher_qs))
            .distinct()
        )


@extend_schema_view(
    list=extend_schema(
        description="get list of fundings",
        responses=FundingSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="serializers",
                description="change serializer",
                required=False,
                type=str,
                enum=("light",),
            ),
        ],
    )
)
class FundingViewSet(
    NestedOrganizationViewMixins, QuerySerializersMixin, viewsets.ReadOnlyModelViewSet
):
    serializer_class = FundingSerializer
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = FundingFilter
    query_serializers = {"light": FundingLightSerializer}
    ordering_fields = ("prices",)

    def get_queryset(self):
        researcher_qs = self.request.user.get_user_related_queryset(
            Researcher.objects.filter(
                user__isnull=False,
                user__groups__organizations__in=(self.organization,),
            )
        )

        return (
            Funding.objects.filter(researchers__in=researcher_qs)
            .prefetch_related(Prefetch("researchers", queryset=researcher_qs))
            .distinct()
        )


@extend_schema_view(
    list=extend_schema(
        description="get list of teachings",
        responses=FundingSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="serializers",
                description="change serializer",
                required=False,
                type=str,
                enum=("light",),
            ),
        ],
    )
)
class TeachingViewSet(
    NestedOrganizationViewMixins, QuerySerializersMixin, viewsets.ReadOnlyModelViewSet
):
    serializer_class = TeachingSerializer
    filter_backends = (DjangoFilterBackend, OrderingFilter)
    filterset_class = TeachingFilter
    query_serializers = {"light": TeachingLightSerializer}

    def get_queryset(self):
        researcher_qs = self.request.user.get_user_related_queryset(
            Researcher.objects.filter(
                user__isnull=False,
                user__groups__organizations__in=(self.organization,),
            )
        )

        return Teaching.objects.filter(researcher__in=researcher_qs).distinct()


class StructureViewSet(NestedOrganizationViewMixins, viewsets.ReadOnlyModelViewSet):
    """crisalid structures (laboratories, teams ...) of the organization"""

    serializer_class = StructureSerializer
    filter_backends = (DjangoFilterBackend,)
    filterset_fields = ("id", "people_group", "generic_type")

    def get_queryset(self) -> QuerySet[Structure]:
        return self.request.user.get_people_group_related_queryset(
            Structure.objects.filter(organization=self.organization).select_related(
                "people_group"
            )
        )

    def _paginated_module(
        self,
        module: str,
        serializer_class: type[BaseSerializer],
        query_filter: type[FilterSet] | None = None,
        **kwargs,
    ) -> Response:
        structure = self.get_object()
        qs = getattr(
            structure.modules_by_user(self.request.user, self.organization), module
        )(**kwargs)

        if query_filter:
            filterset = query_filter(
                data=self.request.query_params,
                queryset=qs,
                request=self.request,
            )
            if not filterset.is_valid():
                return Response(filterset.errors, status=400)
            qs = filterset.qs

        qs = OrderingFilter().filter_queryset(self.request, qs, self)

        return self.get_paginated_response(
            serializer_class(
                self.paginate_queryset(qs),
                many=True,
                context=self.get_serializer_context(),
            ).data
        )

    @extend_schema(responses=StructureLightSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="children")
    def children(self, request, *args, **kwargs):
        """Method to return the sub-structures of the structure"""
        return self._paginated_module(
            "sub_structures", StructureLightSerializer, StructureFilter
        )

    @extend_schema(responses=StructureLightSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="parents")
    def parents(self, request, *args, **kwargs):
        """Method to return the parent structures of the structure"""
        return self._paginated_module(
            "parent_structures", StructureLightSerializer, StructureFilter
        )

    @extend_schema(responses=StructureSupervisionSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="supervising-structures")
    def supervising_structures(self, request, *args, **kwargs):
        """Method to return the structures supervising the structure"""
        return self._paginated_module(
            "supervising_structures", StructureSupervisionSerializer, StructureFilter
        )

    @extend_schema(responses=StructureSupervisionSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="supervised-structures")
    def supervised_structures(self, request, *args, **kwargs):
        """Method to return the structures supervised by the structure"""
        return self._paginated_module(
            "supervised_structures", StructureSupervisionSerializer, StructureFilter
        )

    @extend_schema(
        responses=StructureResearcherSerializer(many=True),
        parameters=[
            OpenApiParameter(
                name="relation_type",
                description="type of the relation to the structure",
                required=False,
                enum=ResearcherStructure.RelationType,
            )
        ],
    )
    @action(detail=True, methods=[HTTPMethod.GET], url_path="researchers")
    def researchers(self, request, *args, **kwargs):
        """Method to return researchers of the structure (and sub-structures) with their position"""
        return self._paginated_module(
            "researchers",
            StructureResearcherSerializer,
            StructureResearcherFilter,
            relation_type=request.query_params.get("relation_type"),
        )

    @extend_schema(responses=StructureDomainSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="domains")
    def domains(self, request, *args, **kwargs):
        """Method to return research domains of the structure documents"""
        return self._paginated_module("domains", StructureDomainSerializer)

    @extend_schema(responses=CollaborationSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="collaborations")
    def collaborations(self, request, *args, **kwargs):
        """Method to return organizations affiliated to the structure documents"""
        return self._paginated_module(
            "collaborations", CollaborationSerializer, AuthorityOrganizationFilter
        )

    @extend_schema(responses=CitationSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="citations")
    def citations(self, request, *args, **kwargs):
        """Method to return journals where the structure documents are published"""
        return self._paginated_module("citations", CitationSerializer, JournalFilter)

    @extend_schema(responses=AwardWithContributorSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="awards")
    def awards(self, request, *args, **kwargs):
        """Method to return awards from all structures researchers"""
        return self._paginated_module(
            "awards", AwardWithContributorSerializer, AwardFilter
        )

    @extend_schema(responses=TeachingSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="teachings")
    def teachings(self, request, *args, **kwargs):
        """Method to return teachings from all structures researchers"""
        return self._paginated_module("teachings", TeachingSerializer, TeachingFilter)

    @extend_schema(responses=FundingSerializer(many=True))
    @action(detail=True, methods=[HTTPMethod.GET], url_path="fundings")
    def fundings(self, request, *args, **kwargs):
        """Method to return fundings from all structures researchers"""
        return self._paginated_module("fundings", FundingSerializer, FundingFilter)
