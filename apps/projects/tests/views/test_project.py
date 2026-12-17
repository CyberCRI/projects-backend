import datetime
import json
import random

from django.core import serializers
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import make_aware
from faker import Faker
from parameterized import parameterized
from rest_framework import status

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.accounts.models import PeopleGroup, PrivacySettings
from apps.accounts.utils import get_superadmins_group
from apps.announcements.factories import AnnouncementFactory
from apps.commons.enums import SDG, Language
from apps.commons.models import GroupData
from apps.commons.test import JwtAPITestCase, TestRoles
from apps.feedbacks.factories import FollowFactory
from apps.files.factories import AttachmentFileFactory, AttachmentLinkFactory
from apps.organizations.factories import (
    OrganizationFactory,
    ProjectCategoryFactory,
    TemplateFactory,
)
from apps.projects.factories import (
    BlogEntryFactory,
    GoalFactory,
    ProjectFactory,
)
from apps.projects.models import Project
from apps.skills.factories import TagFactory


def modeljson(model):
    return json.loads(serializers.serialize("json", [model]))[0]["fields"]


faker = Faker()


class CreateProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.category = ProjectCategoryFactory(organization=cls.organization)
        cls.template = TemplateFactory(
            organization=cls.organization, categories=[cls.category]
        )
        cls.members = UserFactory.create_batch(2)
        cls.reviewers = UserFactory.create_batch(2)
        cls.owners = UserFactory.create_batch(2)
        cls.member_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )
        cls.reviewer_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )
        cls.owner_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )
        cls.tags = TagFactory.create_batch(3)

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_201_CREATED),
            (TestRoles.ORG_ADMIN, status.HTTP_201_CREATED),
            (TestRoles.ORG_FACILITATOR, status.HTTP_201_CREATED),
            (TestRoles.ORG_USER, status.HTTP_201_CREATED),
            (TestRoles.ORG_VIEWER, status.HTTP_403_FORBIDDEN),
        ]
    )
    def test_create_project(self, role, expected_code):
        user = self.get_parameterized_test_user(role, instances=[self.organization])
        self.client.force_authenticate(user)
        payload = {
            "organizations_codes": [self.organization.code],
            "title": faker.sentence(),
            "description": faker.text(),
            "is_shareable": faker.boolean(),
            "purpose": faker.sentence(),
            "language": random.choice(Language.values),  # nosec
            "publication_status": random.choice(Project.PublicationStatus.values),  # nosec
            "life_status": random.choice(Project.LifeStatus.values),  # nosec
            "sdgs": random.choices(SDG.values, k=3),  # nosec
            "project_categories_ids": [self.category.id],
            "template_id": self.template.id,
            "tags": [t.id for t in self.tags],
        }
        response = self.client.post(reverse("Project-list"), data=payload)
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_201_CREATED:
            content = response.json()

            self.assertEqual(content["title"], payload["title"])
            self.assertEqual(content["description"], payload["description"])
            self.assertEqual(content["is_shareable"], payload["is_shareable"])
            self.assertEqual(content["purpose"], payload["purpose"])
            self.assertEqual(content["language"], payload["language"])
            self.assertEqual(
                content["publication_status"], payload["publication_status"]
            )
            self.assertEqual(content["life_status"], payload["life_status"])
            self.assertEqual(content["sdgs"], payload["sdgs"])
            self.assertEqual(content["template"]["id"], self.template.id)
            self.assertEqual(
                {o["code"] for o in content["organizations"]},
                set(payload["organizations_codes"]),
            )
            self.assertSetEqual(
                {c["id"] for c in content["categories"]},
                set(payload["project_categories_ids"]),
            )
            self.assertSetEqual(
                {t["id"] for t in content["tags"]}, set(payload["tags"])
            )


class UpdateProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.category = ProjectCategoryFactory(
            organization=cls.organization,
            is_reviewable=True,
            only_reviewer_can_publish=True,
        )
        cls.template = TemplateFactory(
            organization=cls.organization, categories=[cls.category]
        )
        cls.tags = TagFactory.create_batch(3)
        cls.project = ProjectFactory(organizations=[cls.organization])

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_ADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_FACILITATOR, status.HTTP_200_OK),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_200_OK),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_200_OK),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_200_OK),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_200_OK),
        ]
    )
    def test_update_project(self, role, expected_code):
        user = self.get_parameterized_test_user(role, instances=[self.project])
        self.client.force_authenticate(user)
        payload = {
            "title": faker.sentence(),
            "description": faker.text(),
            "is_shareable": faker.boolean(),
            "purpose": faker.sentence(),
            "language": random.choice(Language.values),  # nosec
            "publication_status": random.choice(Project.PublicationStatus.values),  # nosec
            "life_status": random.choice(Project.LifeStatus.values),  # nosec
            "sdgs": random.choices(SDG.values, k=3),  # nosec
            "tags": [random.choice(self.tags).id],  # nosec
            "project_categories_ids": [self.category.id],
            "template_id": self.template.id,
        }
        response = self.client.patch(
            reverse("Project-detail", args=(self.project.id,)), data=payload
        )
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_200_OK:
            content = response.json()
            self.assertEqual(content["title"], payload["title"])
            self.assertEqual(content["description"], payload["description"])
            self.assertEqual(content["is_shareable"], payload["is_shareable"])
            self.assertEqual(content["purpose"], payload["purpose"])
            self.assertEqual(content["language"], payload["language"])
            self.assertEqual(
                content["publication_status"], payload["publication_status"]
            )
            self.assertEqual(content["life_status"], payload["life_status"])
            self.assertEqual(content["sdgs"], payload["sdgs"])
            self.assertEqual(content["template"]["id"], self.template.id)
            self.assertSetEqual(
                {t["id"] for t in content["tags"]}, set(payload["tags"])
            )
            self.assertSetEqual(
                {c["id"] for c in content["categories"]},
                set(payload["project_categories_ids"]),
            )

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_ADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_FACILITATOR, status.HTTP_200_OK),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_400_BAD_REQUEST),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_200_OK),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_400_BAD_REQUEST),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_200_OK),
        ]
    )
    def test_update_project_only_reviewer_can_update(self, role, expected_code):
        project = ProjectFactory(
            organizations=[self.organization],
            categories=[self.category],
            publication_status=Project.PublicationStatus.PRIVATE,
            life_status=Project.LifeStatus.TO_REVIEW,
        )
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        payload = {"publication_status": Project.PublicationStatus.PUBLIC}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, expected_code)
        content = response.json()
        if expected_code == status.HTTP_200_OK:
            self.assertEqual(
                content["publication_status"], payload["publication_status"]
            )
        if expected_code == status.HTTP_400_BAD_REQUEST:
            self.assertApiValidationError(
                response,
                {
                    "publication_status": [
                        "Only a reviewer can change this project's visibility"
                    ]
                },
            )


class DeleteProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_ADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_FACILITATOR, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_204_NO_CONTENT),
        ]
    )
    def test_delete_project(self, role, expected_code):
        project = ProjectFactory(organizations=[self.organization])
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        response = self.client.delete(reverse("Project-detail", args=(project.id,)))
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_204_NO_CONTENT:
            project.refresh_from_db()
            self.assertFalse(Project.objects.filter(id=project.id).exists())
            self.assertIsNotNone(project.deleted_at)


class ProjectMembersTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.members = UserFactory.create_batch(2)
        cls.owners = UserFactory.create_batch(2)
        cls.reviewers = UserFactory.create_batch(2)
        cls.member_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )
        cls.owner_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )
        cls.reviewer_groups = PeopleGroupFactory.create_batch(
            2, organization=cls.organization
        )

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_ADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_FACILITATOR, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_204_NO_CONTENT),
        ]
    )
    def test_add_project_member(self, role, expected_code):
        project = ProjectFactory(organizations=[self.organization])
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        payload = {
            "members": [m.id for m in self.members],
            "owners": [r.id for r in self.owners],
            "reviewers": [r.id for r in self.reviewers],
        }
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_204_NO_CONTENT:
            for member in self.members:
                self.assertIn(member, project.members.all())
            for owner in self.owners:
                self.assertIn(owner, project.owners.all())
            for reviewer in self.reviewers:
                self.assertIn(reviewer, project.reviewers.all())

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_ADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_FACILITATOR, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_403_FORBIDDEN),
        ]
    )
    def test_add_project_group(self, role, expected_code):
        project = ProjectFactory(organizations=[self.organization])
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        payload = {
            "member_groups": [pg.id for pg in self.member_groups],
            "owner_groups": [pg.id for pg in self.owner_groups],
            "reviewer_groups": [pg.id for pg in self.reviewer_groups],
        }
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_204_NO_CONTENT:
            for people_group in self.member_groups:
                self.assertIn(people_group, project.member_groups.all())
            for people_group in self.owner_groups:
                self.assertIn(people_group, project.owner_groups.all())
            for people_group in self.reviewer_groups:
                self.assertIn(people_group, project.reviewer_groups.all())

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_ADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_FACILITATOR, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_204_NO_CONTENT),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_204_NO_CONTENT),
        ]
    )
    def test_remove_project_member(self, role, expected_code):
        # Create project with owner to avoid error when removing last owner
        project = ProjectFactory(organizations=[self.organization], with_owner=True)
        project.members.add(*self.members)
        project.owners.add(*self.owners)
        project.reviewers.add(*self.reviewers)
        project.member_groups.add(*self.member_groups)
        project.owner_groups.add(*self.owner_groups)
        project.reviewer_groups.add(*self.reviewer_groups)
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        payload = {
            "users": [u.id for u in self.members + self.owners + self.reviewers],
            "people_groups": [
                pg.id
                for pg in self.member_groups + self.owner_groups + self.reviewer_groups
            ],
        }
        response = self.client.post(
            reverse("Project-member-remove-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_204_NO_CONTENT:
            for member in self.members:
                self.assertNotIn(member, project.members.all())
            for owner in self.owners:
                self.assertNotIn(owner, project.owners.all())
            for reviewer in self.reviewers:
                self.assertNotIn(reviewer, project.reviewers.all())
            for people_group in self.member_groups:
                self.assertNotIn(people_group, project.member_groups.all())
            for people_group in self.owner_groups:
                self.assertNotIn(people_group, project.owner_groups.all())
            for people_group in self.reviewer_groups:
                self.assertNotIn(people_group, project.reviewer_groups.all())

    def test_remove_project_member_self(self):
        # Create project with owner to avoid error when removing last owner
        project = ProjectFactory(organizations=[self.organization], with_owner=True)
        to_delete = UserFactory()
        project.members.add(to_delete)
        self.client.force_authenticate(to_delete)
        response = self.client.delete(
            reverse("Project-remove-self", args=(project.id,))
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertNotIn(to_delete, project.members.all())


class ProjectAddTeamPermissionsTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.other_organization = OrganizationFactory()
        cls.people_group = PeopleGroupFactory(
            organization=cls.other_organization,
            publication_status=PeopleGroup.PublicationStatus.PUBLIC,
        )

    @parameterized.expand(
        [
            (TestRoles.GROUP_MANAGER, status.HTTP_204_NO_CONTENT),
            (TestRoles.GROUP_LEADER, status.HTTP_204_NO_CONTENT),
            (TestRoles.GROUP_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.ORG_ADMIN, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_FACILITATOR, status.HTTP_204_NO_CONTENT),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
        ]
    )
    def test_project_owner_add_group(self, group_role, expected_code):
        project = ProjectFactory(organizations=[self.organization])
        # group_role is the user's role on the people group (or its organization)
        user = self.get_parameterized_test_user(
            group_role, instances=[self.people_group]
        )
        user.groups.add(project.get_owners())
        self.client.force_authenticate(user)
        for role in [
            GroupData.Role.MEMBER_GROUPS,
            GroupData.Role.OWNER_GROUPS,
            GroupData.Role.REVIEWER_GROUPS,
        ]:
            response = self.client.post(
                reverse("Project-member-add-member", args=(project.id,)),
                data={role: [self.people_group.id]},
            )
            self.assertEqual(response.status_code, expected_code)
            if expected_code == status.HTTP_204_NO_CONTENT:
                self.assertIn(self.people_group, getattr(project, role).all(), msg=role)
            else:
                self.assertApiPermissionError(
                    response,
                    "You do not have the rights to add this group to the project",
                )
                self.assertFalse(
                    project.groups.filter(people_groups=self.people_group).exists()
                )

    def test_project_org_admin_add_group_from_other_organization(self):
        project = ProjectFactory(organizations=[self.organization])
        user = self.get_parameterized_test_user(
            TestRoles.ORG_ADMIN, instances=[self.organization]
        )
        self.client.force_authenticate(user)
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)),
            data={"member_groups": [self.people_group.id]},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn(self.people_group, project.member_groups.all())

    def test_add_several_groups_with_one_forbidden(self):
        project = ProjectFactory(organizations=[self.organization])
        allowed_group = PeopleGroupFactory(organization=self.other_organization)
        user = UserFactory(groups=[project.get_owners(), allowed_group.get_managers()])
        self.client.force_authenticate(user)
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)),
            data={"member_groups": [allowed_group.id, self.people_group.id]},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn(allowed_group, project.member_groups.all())
        self.assertNotIn(self.people_group, project.member_groups.all())

    @parameterized.expand(
        [
            (PrivacySettings.PrivacyChoices.PUBLIC, status.HTTP_204_NO_CONTENT),
            (PrivacySettings.PrivacyChoices.HIDE, status.HTTP_403_FORBIDDEN),
        ]
    )
    def test_project_owner_add_user(self, publication_status, expected_code):
        project = ProjectFactory(organizations=[self.organization])
        user = UserFactory(groups=[project.get_owners()])
        to_add = UserFactory(publication_status=publication_status)
        self.client.force_authenticate(user)
        for role in [
            GroupData.Role.MEMBERS,
            GroupData.Role.OWNERS,
            GroupData.Role.REVIEWERS,
        ]:
            response = self.client.post(
                reverse("Project-member-add-member", args=(project.id,)),
                data={role: [to_add.id]},
            )
            self.assertEqual(response.status_code, expected_code)
            if expected_code == status.HTTP_204_NO_CONTENT:
                self.assertIn(to_add, getattr(project, role).all(), msg=role)
            else:
                self.assertApiPermissionError(
                    response,
                    "You do not have the rights to add this user to the project",
                )
                self.assertFalse(project.groups.filter(users=to_add).exists())

    def test_add_org_private_user(self):
        project = ProjectFactory(organizations=[self.organization])
        to_add = UserFactory(
            publication_status=PrivacySettings.PrivacyChoices.ORGANIZATION,
            groups=[self.other_organization.get_users()],
        )
        outsider = UserFactory(groups=[project.get_owners()])
        self.client.force_authenticate(outsider)
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)),
            data={"members": [to_add.id]},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn(to_add, project.members.all())

        same_org_owner = UserFactory(
            groups=[project.get_owners(), self.other_organization.get_users()]
        )
        self.client.force_authenticate(same_org_owner)
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)),
            data={"members": [to_add.id]},
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertIn(to_add, project.members.all())

    def test_add_hidden_user_among_visible_users(self):
        project = ProjectFactory(organizations=[self.organization])
        user = UserFactory(groups=[project.get_owners()])
        visible = UserFactory(publication_status=PrivacySettings.PrivacyChoices.PUBLIC)
        hidden = UserFactory(publication_status=PrivacySettings.PrivacyChoices.HIDE)
        self.client.force_authenticate(user)
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)),
            data={"members": [visible.id, hidden.id]},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn(visible, project.members.all())
        self.assertNotIn(hidden, project.members.all())


class DuplicateProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.category = ProjectCategoryFactory(organization=cls.organization)
        cls.project = ProjectFactory(
            publication_status=Project.PublicationStatus.PUBLIC,
            organizations=[cls.organization],
            categories=[cls.category],
            header_image=cls.get_test_image(),
        )
        blog_entries = BlogEntryFactory.create_batch(3, project=cls.project)
        GoalFactory.create_batch(3, project=cls.project)
        AttachmentLinkFactory.create_batch(3, project=cls.project)
        AttachmentFileFactory.create_batch(3, project=cls.project)
        AnnouncementFactory.create_batch(3, project=cls.project)
        tags = TagFactory.create_batch(3)
        cls.project.tags.set(tags)
        images = [cls.get_test_image() for _ in range(3)]
        cls.project.images.set(images)
        cls.project.description = "\n".join(
            [
                f'<img src="/v1/project/{cls.project.pk}/image/{i.pk}/" />'
                for i in images
            ]
        )
        cls.project.save()
        blog_entries_images = [cls.get_test_image() for _ in range(3)]
        blog_entries[0].images.add(*blog_entries_images)
        blog_entries[0].content = "\n".join(
            [
                f'<img src="/v1/project/{cls.project.pk}/blog-entry-image/{i.pk}/" />'
                for i in blog_entries_images
            ]
        )
        blog_entries[0].save()

    def check_duplicated_project(
        self, duplicated_project: Project, initial_project: Project
    ):
        fields = [
            "is_locked",
            "title",
            "is_shareable",
            "purpose",
            "language",
            "life_status",
            "template",
        ]
        many_to_many_fields = ["categories", "tags", "linked_projects"]
        related_fields = [
            "goals",
            "links",
            "files",
            "announcements",
            "locations",
        ]
        list_fields = ["sdgs"]
        self.assertEqual(
            duplicated_project.publication_status,
            Project.PublicationStatus.PRIVATE,
        )
        self.assertNotEqual(duplicated_project.created_at, initial_project.created_at)
        self.assertNotEqual(duplicated_project.updated_at, initial_project.updated_at)
        for field in fields:
            self.assertEqual(
                getattr(duplicated_project, field), getattr(initial_project, field)
            )

        for field in list_fields:
            self.assertSetEqual(
                set(getattr(duplicated_project, field)),
                set(getattr(initial_project, field)),
            )

        for field in many_to_many_fields:
            self.assertSetEqual(
                {item.id for item in getattr(duplicated_project, field).all()},
                {item.id for item in getattr(initial_project, field).all()},
            )

        for related_field in related_fields:
            self.assertEqual(
                getattr(duplicated_project, related_field).count(),
                getattr(initial_project, related_field).count(),
            )
            duplicated_field = [
                {
                    key: value
                    for key, value in modeljson(item).items()
                    if key not in ["id", "project", "created_at", "updated_at", "file"]
                }
                for item in getattr(duplicated_project, related_field).all()
            ]
            initial_field = [
                {
                    key: value
                    for key, value in modeljson(item).items()
                    if key not in ["id", "project", "created_at", "updated_at", "file"]
                }
                for item in getattr(initial_project, related_field).all()
            ]
            self.assertEqual(len(duplicated_field), len(initial_field))
            for item in duplicated_field:
                self.assertIn(item, initial_field)

        self.assertEqual(
            duplicated_project.images.count(), initial_project.images.count()
        )
        initial_images_ids = (initial_project.images.values_list("id", flat=True),)
        for duplicated_image in duplicated_project.images.all():
            self.assertNotIn(duplicated_image.id, initial_images_ids)
            self.assertIn(
                f'<img src="/v1/project/{duplicated_project.id}/image/{duplicated_image.id}/" />',
                duplicated_project.description,
            )

        self.assertEqual(
            duplicated_project.modules.blogs().count(),
            initial_project.modules.blogs().count(),
        )

        initial_blogs_ids = initial_project.modules.blogs().values_list("id", flat=True)
        initial_blogs_images_ids = (
            initial_project.modules.blogs()
            .values_list("images__id", flat=True)
            .distinct()
        )

        for blog in duplicated_project.modules.blogs():
            self.assertNotIn(blog.id, initial_blogs_ids)

            duplicate_blogs_images_ids = blog.images.values_list(
                "id", flat=True
            ).distinct()
            for image_id in duplicate_blogs_images_ids:
                self.assertNotIn(image_id, initial_blogs_images_ids)

                self.assertIn(
                    f'<img src="/v1/project/{duplicated_project.id}/blog-entry-image/{image_id}/" />',
                    blog.content,
                )

        self.assertEqual(
            duplicated_project.duplicated_from,
            initial_project.id,
        )

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_201_CREATED),
            (TestRoles.ORG_ADMIN, status.HTTP_201_CREATED),
            (TestRoles.ORG_FACILITATOR, status.HTTP_201_CREATED),
            (TestRoles.ORG_USER, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_MEMBER, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_OWNER, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_201_CREATED),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_201_CREATED),
        ]
    )
    def test_duplicate_project(self, role, expected_code):
        user = self.get_parameterized_test_user(role, instances=[self.project])
        self.client.force_authenticate(user)
        response = self.client.post(
            reverse("Project-duplicate", args=(self.project.id,))
        )
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_201_CREATED:
            initial_response = self.client.get(
                reverse("Project-detail", args=(self.project.id,))
            )
            self.assertEqual(initial_response.status_code, status.HTTP_200_OK)
            duplicate = Project.objects.get(id=response.json()["id"])

            self.check_duplicated_project(duplicate, self.project)


class LockUnlockProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.organization = OrganizationFactory()

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_ADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_FACILITATOR, status.HTTP_200_OK),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_200_OK),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_200_OK),
            (TestRoles.PROJECT_MEMBER_GROUP, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER_GROUP, status.HTTP_200_OK),
            (TestRoles.PROJECT_REVIEWER_GROUP, status.HTTP_200_OK),
        ]
    )
    def test_lock_project(self, role, expected_code):
        project = ProjectFactory(organizations=[self.organization], is_locked=False)
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        response = self.client.post(reverse("Project-lock", args=(project.id,)))
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_200_OK:
            project.refresh_from_db()
            self.assertTrue(project.is_locked)

    @parameterized.expand(
        [
            (TestRoles.ANONYMOUS, status.HTTP_401_UNAUTHORIZED),
            (TestRoles.DEFAULT, status.HTTP_403_FORBIDDEN),
            (TestRoles.SUPERADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_ADMIN, status.HTTP_200_OK),
            (TestRoles.ORG_FACILITATOR, status.HTTP_200_OK),
            (TestRoles.ORG_USER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_MEMBER, status.HTTP_403_FORBIDDEN),
            (TestRoles.PROJECT_OWNER, status.HTTP_200_OK),
            (TestRoles.PROJECT_REVIEWER, status.HTTP_200_OK),
        ]
    )
    def test_unlock_project(self, role, expected_code):
        project = ProjectFactory(organizations=[self.organization], is_locked=True)
        user = self.get_parameterized_test_user(role, instances=[project])
        self.client.force_authenticate(user)
        response = self.client.post(reverse("Project-unlock", args=(project.id,)))
        self.assertEqual(response.status_code, expected_code)
        if expected_code == status.HTTP_200_OK:
            project.refresh_from_db()
            self.assertFalse(project.is_locked)


class FilterSearchOrderProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization_1 = OrganizationFactory()
        cls.organization_2 = OrganizationFactory()
        cls.organization_3 = OrganizationFactory(parent=cls.organization_1)
        cls.category_1 = ProjectCategoryFactory(organization=cls.organization_1)
        cls.category_2 = ProjectCategoryFactory(organization=cls.organization_2)
        cls.category_3 = ProjectCategoryFactory(organization=cls.organization_3)
        cls.tag_1 = TagFactory()
        cls.tag_2 = TagFactory()
        cls.tag_3 = TagFactory()
        cls.date_1 = make_aware(datetime.datetime(2020, 1, 1))
        cls.date_2 = make_aware(datetime.datetime(2021, 1, 1))
        cls.date_3 = make_aware(datetime.datetime(2022, 1, 1))

        cls.project_1 = ProjectFactory(
            organizations=[cls.organization_1],
            categories=[cls.category_1],
            language="fr",
            sdgs=[1, 2],
            life_status=Project.LifeStatus.TO_REVIEW,
        )
        cls.project_2 = ProjectFactory(
            organizations=[cls.organization_2],
            categories=[cls.category_2],
            language="en",
            sdgs=[2, 3],
            life_status=Project.LifeStatus.RUNNING,
        )
        cls.project_3 = ProjectFactory(
            organizations=[cls.organization_3],
            categories=[cls.category_3],
            language="en",
            sdgs=[3, 4],
            life_status=Project.LifeStatus.COMPLETED,
        )
        cls.project_1.tags.add(cls.tag_1, cls.tag_2)
        cls.project_2.tags.add(cls.tag_2, cls.tag_3)
        cls.project_3.tags.add(cls.tag_3)
        cls.user_1 = UserFactory(
            groups=[cls.project_1.get_owners(), cls.project_2.get_reviewers()]
        )
        cls.user_2 = UserFactory(
            groups=[cls.project_2.get_members(), cls.project_3.get_reviewers()]
        )
        cls.user_3 = UserFactory(
            groups=[cls.project_2.get_owners(), cls.project_3.get_owners()]
        )
        cls.people_group_1 = PeopleGroupFactory(organization=cls.organization_1)
        cls.people_group_2 = PeopleGroupFactory(organization=cls.organization_2)
        cls.people_group_3 = PeopleGroupFactory(organization=cls.organization_3)
        cls.project_1.owner_groups.add(cls.people_group_1)
        cls.project_2.reviewer_groups.add(cls.people_group_1)
        cls.project_2.member_groups.add(cls.people_group_2)
        cls.project_3.reviewer_groups.add(cls.people_group_2)
        cls.project_2.owner_groups.add(cls.people_group_3)
        cls.project_3.owner_groups.add(cls.people_group_3)
        Project.objects.filter(id=cls.project_1.id).update(
            created_at=cls.date_1, updated_at=cls.date_1
        )
        Project.objects.filter(id=cls.project_2.id).update(
            created_at=cls.date_2, updated_at=cls.date_2
        )
        Project.objects.filter(id=cls.project_3.id).update(
            created_at=cls.date_3, updated_at=cls.date_3
        )
        cls.superadmin = UserFactory(groups=[get_superadmins_group()])

    def setUp(self) -> None:
        super().setUp()
        self.client.force_authenticate(self.superadmin)

    def test_filter_by_category(self):
        response = self.client.get(
            reverse("Project-list")
            + f"?categories={self.category_1.id},{self.category_2.id}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_filter_by_organization_code(self):
        response = self.client.get(
            reverse("Project-list") + f"?organizations={self.organization_1.code}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_3.id},
        )

    def test_filter_by_language(self):
        response = self.client.get(reverse("Project-list") + "?languages=en")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_2.id, self.project_3.id},
        )

    def test_filter_by_members(self):
        response = self.client.get(
            reverse("Project-list") + f"?members={self.user_2.id},{self.user_3.id}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_2.id, self.project_3.id},
        )

    def test_filter_by_group_members(self):
        response = self.client.get(
            reverse("Project-list")
            + f"?group_members={self.people_group_2.id},{self.people_group_3.id}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_2.id, self.project_3.id},
        )

    def test_filter_by_sdgs(self):
        response = self.client.get(reverse("Project-list") + "?sdgs=1,4,7")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_3.id},
        )

    def test_filter_by_tags(self):
        response = self.client.get(
            reverse("Project-list") + f"?tags={self.tag_1.id},{self.tag_2.id}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_filter_by_member_role(self):
        response = self.client.get(
            reverse("Project-list")
            + f"?members={self.user_1.id},{self.user_2.id}"
            + f"&member_role={GroupData.Role.OWNERS},{GroupData.Role.MEMBERS}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertSetEqual(
            {p["id"] for p in response.data["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_filter_by_group_role(self):
        response = self.client.get(
            reverse("Project-list")
            + f"?group_members={self.people_group_1.id},{self.people_group_2.id}"
            + f"&group_role={GroupData.Role.OWNER_GROUPS},{GroupData.Role.MEMBER_GROUPS}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertSetEqual(
            {p["id"] for p in response.data["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_filter_by_life_status(self):
        response = self.client.get(
            reverse("Project-list")
            + f"?life_status={Project.LifeStatus.RUNNING},{Project.LifeStatus.COMPLETED}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(
            {p["id"] for p in response.data["results"]},
            {self.project_2.id, self.project_3.id},
        )

    def test_filter_by_creation_year(self):
        response = self.client.get(reverse("Project-list") + "?creation_year=2020,2021")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_filter_by_ids_and_slugs(self):
        response = self.client.get(
            reverse("Project-list") + f"?ids={self.project_1.id},{self.project_2.slug}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 2)
        self.assertEqual(
            {p["id"] for p in content["results"]},
            {self.project_1.id, self.project_2.id},
        )

    def test_order_by_created_date(self):
        response = self.client.get(reverse("Project-list") + "?ordering=created_at")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 3)
        self.assertLess(
            content["results"][0]["created_at"],
            content["results"][1]["created_at"],
        )
        self.assertLess(
            content["results"][1]["created_at"],
            content["results"][2]["created_at"],
        )

    def test_order_by_created_date_reverse(self):
        response = self.client.get(reverse("Project-list") + "?ordering=-created_at")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 3)
        self.assertGreater(
            content["results"][0]["created_at"],
            content["results"][1]["created_at"],
        )
        self.assertGreater(
            content["results"][1]["created_at"],
            content["results"][2]["created_at"],
        )

    def test_order_by_updated_date(self):
        response = self.client.get(reverse("Project-list") + "?ordering=updated_at")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 3)
        self.assertLess(
            content["results"][0]["updated_at"],
            content["results"][1]["updated_at"],
        )
        self.assertLess(
            content["results"][1]["updated_at"],
            content["results"][2]["updated_at"],
        )

    def test_order_by_updated_date_reverse(self):
        response = self.client.get(reverse("Project-list") + "?ordering=-updated_at")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        content = response.json()
        self.assertEqual(content["count"], 3)
        self.assertGreater(
            content["results"][0]["updated_at"],
            content["results"][1]["updated_at"],
        )
        self.assertGreater(
            content["results"][1]["updated_at"],
            content["results"][2]["updated_at"],
        )


class ValidateProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.category = ProjectCategoryFactory(organization=cls.organization)
        cls.organization_2 = OrganizationFactory()
        cls.category_2 = ProjectCategoryFactory(organization=cls.organization_2)
        cls.superadmin = UserFactory(groups=[get_superadmins_group()])

    def test_update_without_organization(self):
        self.client.force_authenticate(self.superadmin)
        project = ProjectFactory(organizations=[self.organization])
        payload = {"organizations_codes": []}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertApiValidationError(
            response,
            {
                "organizations_codes": [
                    "A project must belong to at least one organization"
                ]
            },
        )

    def test_remove_last_member(self):
        self.client.force_authenticate(self.superadmin)
        project = ProjectFactory(organizations=[self.organization], with_owner=True)
        owner = project.owners.first()
        payload = {"users": [owner.id]}
        response = self.client.post(
            reverse("Project-member-remove-member", args=(project.id,)), data=payload
        )
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.content
        )
        self.assertApiValidationError(
            response,
            {"users": ["You cannot remove all the owners of a project"]},
        )

    def test_create_project_in_organization_with_no_rights(self):
        user = UserFactory(groups=[self.organization.get_users()])
        self.client.force_authenticate(user)
        payload = {
            "title": faker.sentence(),
            "organizations_codes": [
                self.organization.code,
                self.organization_2.code,
            ],
            "project_categories_ids": [self.category.id, self.category_2.id],
        }
        response = self.client.post(reverse("Project-list"), data=payload)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertApiPermissionError(
            response,
            "You do not have the rights to add a project in this organization",
        )

    def test_add_project_to_organization_with_no_rights(self):
        project = ProjectFactory(organizations=[self.organization])
        user = UserFactory(groups=[self.organization.get_users(), project.get_owners()])
        self.client.force_authenticate(user)
        payload = {
            "organizations_codes": [
                self.organization.code,
                self.organization_2.code,
            ]
        }
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertApiPermissionError(
            response,
            "You do not have the rights to add a project in this organization",
        )

    def test_update_project_with_two_organizations(self):
        project = ProjectFactory(organizations=[self.organization, self.organization_2])
        user = UserFactory(groups=[self.organization.get_users(), project.get_owners()])
        self.client.force_authenticate(user)
        payload = {"title": faker.sentence()}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()
        self.assertEqual(content["title"], payload["title"])


class MiscProjectTestCase(JwtAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.organization = OrganizationFactory()
        cls.superadmin = UserFactory(groups=[get_superadmins_group()])

    def test_get_slug(self):
        title = "My AMazing TeST ProjeCT !"
        project = ProjectFactory(
            organizations=[self.organization],
            title=title,
            deleted_at=timezone.localtime(timezone.now()),
        )
        self.assertEqual(project.slug, "my-amazing-test-project")
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "my-amazing-test-project-1")
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "my-amazing-test-project-2")

    def test_slug_id_conflict_after_increment(self):
        title = "abcd 1"
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "abcd-1")
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "project-abcd-1-1")
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "project-abcd-1-2")
        title = "abcd 1 1"
        project = ProjectFactory(organizations=[self.organization], title=title)
        self.assertEqual(project.slug, "project-abcd-1-1-1")

    def test_outdated_slug(self):
        self.client.force_authenticate(self.superadmin)

        title_a = "title-a"
        title_b = "title-b"
        title_c = "title-c"
        project = ProjectFactory(title=title_a, organizations=[self.organization])

        # Check that the slug is updated and the old one is stored in outdated_slugs
        payload = {"title": title_b}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        project.refresh_from_db()
        self.assertEqual(project.slug, "title-b")
        self.assertSetEqual({"title-a"}, set(project.outdated_slugs))

        # Check that multiple_slug is correctly updated
        payload = {"title": title_c}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        project.refresh_from_db()
        self.assertEqual(project.slug, "title-c")
        self.assertSetEqual({"title-a", "title-b"}, set(project.outdated_slugs))

        # Check that outdated_slugs are reused if relevant
        payload = {"title": title_b}
        response = self.client.patch(
            reverse("Project-detail", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        project.refresh_from_db()
        self.assertEqual(project.slug, "title-b")
        self.assertSetEqual(
            {"title-a", "title-b", "title-c"}, set(project.outdated_slugs)
        )

        # Check that outdated_slugs respect unicity
        payload = {
            "organizations_codes": [self.organization.code],
            "title": title_a,
            "purpose": faker.sentence(),
        }
        response = self.client.post(reverse("Project-list"), data=payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        content = response.json()
        self.assertEqual(content["slug"], "title-a-1")

        # Check that deleted projects outdated_slugs respect unicity
        project.deleted_at = timezone.localtime(timezone.now())
        project.save()
        payload = {
            "organizations_codes": [self.organization.code],
            "title": title_b,
            "purpose": faker.sentence(),
        }
        response = self.client.post(reverse("Project-list"), data=payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        content = response.json()
        self.assertEqual(content["slug"], "title-b-1")

    def test_blank_raw_slug(self):
        title = "."
        project = ProjectFactory(
            organizations=[self.organization],
            title=title,
            deleted_at=timezone.localtime(timezone.now()),
        )
        self.assertEqual(project.slug, "project-1")

    def test_change_member_role(self):
        self.client.force_authenticate(self.superadmin)
        project = ProjectFactory(organizations=[self.organization])
        user = UserFactory(groups=[project.get_members()])
        payload = {GroupData.Role.OWNERS: [user.id]}
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertIn(user, project.owners.all())
        self.assertNotIn(user, project.members.all())

    def test_is_followed_get(self):
        project = ProjectFactory(organizations=[self.organization])
        user = self.superadmin
        self.client.force_authenticate(user)

        response = self.client.get(reverse("Project-detail", args=(project.id,)))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.json()["is_followed"]["is_followed"])

        follow = FollowFactory(follower=user, project=project)
        response = self.client.get(reverse("Project-detail", args=(project.id,)))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()
        self.assertTrue(content["is_followed"]["is_followed"])
        self.assertEqual(content["is_followed"]["follow_id"], follow.id)

    def test_is_followed_list(self):
        projects = ProjectFactory.create_batch(3, organizations=[self.organization])
        user = self.superadmin
        follow_1 = FollowFactory(follower=user, project=projects[0])
        follow_2 = FollowFactory(follower=user, project=projects[1])
        self.client.force_authenticate(user)

        response = self.client.get(reverse("Project-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        content = response.json()["results"]
        self.assertSetEqual(
            {projects[0].id, projects[1].id},
            {
                p["id"]
                for p in list(
                    filter(lambda x: x["is_followed"]["is_followed"], content)
                )
            },
        )
        self.assertSetEqual(
            {follow_1.id, follow_2.id},
            {
                p["is_followed"]["follow_id"]
                for p in list(
                    filter(lambda x: x["is_followed"]["is_followed"], content)
                )
            },
        )

    def test_add_reviewer_to_public_project(self):
        self.client.force_authenticate(self.superadmin)
        project = ProjectFactory(
            organizations=[self.organization],
            categories=[ProjectCategoryFactory(only_reviewer_can_publish=True)],
        )
        reviewer = UserFactory()
        payload = {GroupData.Role.REVIEWERS: [reviewer.id]}
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        project.refresh_from_db()
        self.assertEqual(project.publication_status, Project.PublicationStatus.PRIVATE)

    def test_add_reviewer_to_reviewed_public_project(self):
        self.client.force_authenticate(self.superadmin)
        project = ProjectFactory(
            organizations=[self.organization],
            categories=[ProjectCategoryFactory(only_reviewer_can_publish=True)],
        )
        UserFactory(groups=[project.get_reviewers()])
        reviewer = UserFactory()
        payload = {GroupData.Role.REVIEWERS: [reviewer.id]}
        response = self.client.post(
            reverse("Project-member-add-member", args=(project.id,)), data=payload
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        project.refresh_from_db()
        self.assertEqual(project.publication_status, Project.PublicationStatus.PUBLIC)
