import datetime

from django.urls import reverse
from parameterized import parameterized
from rest_framework import status

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.accounts.models import PeopleGroup, PrivacySettings
from apps.commons.test import JwtAPITestCase
from apps.organizations.factories import OrganizationFactory
from apps.skills.factories import TagFactory
from services.crisalid.factories import (
    AwardContributorFactory,
    DocumentContributorFactory,
    DocumentFactory,
    ResearcherFactory,
    ResearcherStructureFactory,
    StructureDomainFactory,
    StructureFactory,
    StructureRelationFactory,
)
from services.crisalid.models import (
    Document,
    ResearcherDomains,
    ResearcherStructure,
    Structure,
    StructureRelation,
)

PositionCode = ResearcherStructure.PositionCode
RelationType = ResearcherStructure.RelationType


class UserCrisalidFiltersTestCase(JwtAPITestCase):
    """Researcher filters of the profiles list"""

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.lab = StructureFactory(organization=cls.organization)
        cls.team = StructureFactory(
            organization=cls.organization, generic_type=Structure.GenericType.TEAM
        )
        StructureRelationFactory(structure=cls.team, related_structure=cls.lab)
        cls.domain = TagFactory()

        def user():
            return UserFactory(
                publication_status=PrivacySettings.PrivacyChoices.PUBLIC,
                groups=[cls.organization.get_users()],
            )

        cls.users = {key: user() for key in ("professor", "postdoc", "former", "none")}
        professor = ResearcherFactory(user=cls.users["professor"], h_index=30)
        postdoc = ResearcherFactory(user=cls.users["postdoc"], h_index=5)
        former = ResearcherFactory(user=cls.users["former"], h_index=None)

        ResearcherStructureFactory(
            researcher=professor,
            structure=cls.lab,
            position_code=PositionCode.PR,
            relation_type=RelationType.EMPLOYMENT,
        )
        ResearcherStructureFactory(
            researcher=postdoc,
            structure=cls.team,
            position_code=PositionCode.POST_DOC,
        )
        # affiliation ended: not a current member of the lab
        ResearcherStructureFactory(
            researcher=former,
            structure=cls.lab,
            position_code=PositionCode.PR,
            end_date=datetime.date(2000, 1, 1),
        )

        ResearcherDomains.objects.create(
            researcher=professor, domain=cls.domain, level=80
        )
        ResearcherDomains.objects.create(
            researcher=postdoc, domain=cls.domain, level=20
        )

        article = DocumentFactory(
            document_type=Document.DocumentType.JOURNALARTICLE,
            publication_date=datetime.date(2024, 6, 1),
        )
        book = DocumentFactory(
            document_type=Document.DocumentType.BOOK,
            publication_date=datetime.date(2010, 6, 1),
        )
        DocumentContributorFactory(document=article, researcher=professor)
        DocumentContributorFactory(document=book, researcher=postdoc)
        AwardContributorFactory(researcher=postdoc)

    def list_keys(self, **params) -> set[str]:
        response = self.client.get(reverse("ProjectUser-list"), params)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {user.id: key for key, user in self.users.items()}
        return {
            ids_to_key[result["id"]]
            for result in response.json()["results"]
            if result["id"] in ids_to_key
        }

    @parameterized.expand(
        [
            ({"is_researcher": "true"}, {"professor", "postdoc", "former"}),
            ({"is_researcher": "false"}, {"none"}),
            ({"research_structures": "LAB"}, {"professor"}),
            ({"research_structures_tree": "LAB"}, {"professor", "postdoc"}),
            ({"position_code": "PR"}, {"professor"}),
            ({"position_code": "PR,Post-doc"}, {"professor", "postdoc"}),
            ({"relation_type": "employment"}, {"professor"}),
            # same affiliation: the post-doc is not employed by the team
            ({"position_code": "Post-doc", "relation_type": "employment"}, set()),
            ({"research_domains": "DOMAIN"}, {"professor", "postdoc"}),
            ({"research_domains": "DOMAIN", "min_domain_level": 50}, {"professor"}),
            ({"h_index_min": 10}, {"professor"}),
            ({"h_index_max": 10}, {"postdoc"}),
            ({"has_publications": "true"}, {"professor", "postdoc"}),
            ({"has_publications": "false"}, {"former", "none"}),
            ({"document_types": "Book"}, {"postdoc"}),
            ({"published_after": "2020-01-01"}, {"professor"}),
            # same document: the book is not recent
            ({"document_types": "Book", "published_after": "2020-01-01"}, set()),
            ({"has_awards": "true"}, {"postdoc"}),
            ({"has_patents": "true"}, set()),
        ]
    )
    def test_filter(self, params, expected):
        params = {
            key: value.replace("LAB", str(self.lab.id)).replace(
                "DOMAIN", str(self.domain.id)
            )
            if isinstance(value, str)
            else value
            for key, value in params.items()
        }
        self.assertSetEqual(self.list_keys(**params), expected)


class PeopleGroupCrisalidFiltersTestCase(JwtAPITestCase):
    """Structure filters of the groups list"""

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

        def group():
            return PeopleGroupFactory(
                publication_status=PeopleGroup.PublicationStatus.PUBLIC,
                organization=cls.organization,
            )

        cls.groups = {key: group() for key in ("university", "lab", "team", "none")}
        university = StructureFactory(
            organization=cls.organization,
            people_group=cls.groups["university"],
            generic_type=Structure.GenericType.INSTITUTION,
            external=True,
        )
        lab = StructureFactory(
            organization=cls.organization,
            people_group=cls.groups["lab"],
            generic_type=Structure.GenericType.UNIT,
            national_type="UMR",
            main_mission=Structure.MissionType.RESEARCH,
        )
        team = StructureFactory(
            organization=cls.organization,
            people_group=cls.groups["team"],
            generic_type=Structure.GenericType.TEAM,
        )
        StructureRelationFactory(
            structure=lab,
            related_structure=university,
            position=StructureRelation.Position.MAIN_SUPERVISION,
        )
        StructureRelationFactory(structure=team, related_structure=lab)
        cls.domain = TagFactory()
        StructureDomainFactory(structure=lab, domain=cls.domain)
        cls.university = university

    def list_keys(self, **params) -> set[str]:
        response = self.client.get(
            reverse("PeopleGroup-list", args=(self.organization.code,)), params
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids_to_key = {group.id: key for key, group in self.groups.items()}
        return {
            ids_to_key[result["id"]]
            for result in response.json()["results"]
            if result["id"] in ids_to_key
        }

    @parameterized.expand(
        [
            ({"is_structure": "true"}, {"university", "lab", "team"}),
            ({"is_structure": "false"}, {"none"}),
            ({"structure_generic_type": "unit,team"}, {"lab", "team"}),
            ({"structure_main_mission": "research"}, {"lab"}),
            ({"structure_national_type": "UMR"}, {"lab"}),
            ({"structure_external": "true"}, {"university"}),
            ({"structure_domains": "DOMAIN"}, {"lab"}),
            ({"structure_parent": "UNIVERSITY"}, {"lab", "team"}),
            ({"structure_supervised_by": "UNIVERSITY"}, {"lab"}),
        ]
    )
    def test_filter(self, params, expected):
        params = {
            key: value.replace("UNIVERSITY", str(self.university.id)).replace(
                "DOMAIN", str(self.domain.id)
            )
            for key, value in params.items()
        }
        self.assertSetEqual(self.list_keys(**params), expected)
