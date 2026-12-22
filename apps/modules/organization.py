from django.db.models import QuerySet

from apps.accounts.models import PeopleGroup, ProjectUser
from apps.announcements.models import Announcement
from apps.files.models import AttachmentFile
from apps.modules.base import (
    AbstractModules,
    register_module,
)
from apps.newsfeed.models import Event, Instruction, News
from apps.organizations.models import Organization, ProjectCategory
from apps.projects.models import Project
from services.crisalid.models.researcher import Researcher
from services.crisalid.models.structure import Structure


@register_module(Organization)
class OrganizationModules(AbstractModules):
    instance: Organization
    organization = None

    def categories(self) -> QuerySet[ProjectCategory]:
        return self.instance.project_categories.all()

    def projects(self) -> QuerySet[Project]:
        return self.user.get_project_queryset().filter(
            organizations__in=(self.instance,)
        )

    def groups(self) -> QuerySet[PeopleGroup]:
        return self.user.get_people_group_queryset().filter(organization=self.instance)

    def announcements(self) -> QuerySet[Announcement]:
        return Announcement.objects.filter(project__in=self.projects())

    def events(self) -> QuerySet[Event]:
        return Event.objects.filter(organization=self.instance)

    def news(self) -> QuerySet[News]:
        return News.objects.filter(organization=self.instance)

    def instructions(self) -> QuerySet[Instruction]:
        return Instruction.objects.filter(organization=self.instance)

    def structures(self) -> QuerySet[Structure]:
        return Structure.objects.filter(organization=self.instance)

    def users(self) -> QuerySet[ProjectUser]:
        return self.user.get_user_queryset().filter(
            groups__organizations__in=(self.instance,)
        )

    def researchers(self) -> QuerySet[Researcher]:
        return Researcher.objects.filter(user__in=self.users())

    def files(self) -> QuerySet[AttachmentFile]:
        return self.instance.attachment_files.all()
