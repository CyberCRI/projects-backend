from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone

from apps.announcements.models import Announcement
from apps.feedbacks.models import Comment
from apps.files.models import AttachmentFile, AttachmentLink
from apps.projects.models import (
    BlogEntry,
    Goal,
    LinkedProject,
    Location,
    Project,
    ProjectTab,
    ProjectTabItem,
)
from apps.projects.tasks import sync_project_tabs


@receiver(post_save, sender="projects.BlogEntry")
def on_blog_entry_change(
    sender: type[BlogEntry], instance: BlogEntry, created: bool, **kwargs
):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " blog entry"
    project.save()


@receiver(post_delete, sender="projects.BlogEntry")
def on_blog_entry_delete(sender: type[BlogEntry], instance: BlogEntry, **kwargs):
    project = instance.project
    project._change_reason = "Removed blog entry"
    project.save()


@receiver(post_save, sender="projects.Goal")
def on_goal_change(sender: type[Goal], instance: Goal, created: bool, **kwargs):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " goal"
    project.save()


@receiver(post_delete, sender="projects.Goal")
def on_goal_delete(sender: type[Goal], instance: Goal, **kwargs):
    project = instance.project
    project._change_reason = "Removed goal"
    project.save()


@receiver(post_save, sender="projects.Location")
def on_location_change(
    sender: type[Location], instance: Location, created: bool, **kwargs
):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " location"
    project.save()


@receiver(post_delete, sender="projects.Location")
def on_location_delete(sender: type[Location], instance: Location, **kwargs):
    project = instance.project
    project._change_reason = "Removed location"
    project.save()


@receiver(post_save, sender="projects.LinkedProject")
def on_linked_project_change(
    sender: type[LinkedProject],
    instance: LinkedProject,
    created: bool,
    **kwargs,
):
    project = instance.target
    action = "Added" if created else "Updated"
    project._change_reason = action + " linked project"
    project.save()


@receiver(post_delete, sender="projects.LinkedProject")
def on_linked_project_delete_post(
    sender: type[LinkedProject], instance: LinkedProject, **kwargs
):
    project = instance.target
    project._change_reason = "Removed linked project"
    project.save()


@receiver(post_save, sender="feedbacks.Comment")
def on_comment_change(
    sender: type[Comment], instance: Comment, created: bool, **kwargs
):
    project = instance.project
    action = "Added" if created else ("Removed" if instance.deleted_at else "Updated")
    project._change_reason = action + " comment"
    project.save()


@receiver(post_save, sender="files.AttachmentLink")
def on_attachment_link_change(
    sender: type[AttachmentLink],
    instance: AttachmentLink,
    created: bool,
    **kwargs,
):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " attachment link"
    project.save()


@receiver(post_delete, sender="files.AttachmentLink")
def on_attachment_link_delete(
    sender: type[AttachmentLink], instance: AttachmentLink, **kwargs
):
    project = instance.project
    project._change_reason = "Removed attachment link"
    project.save()


@receiver(post_save, sender="files.AttachmentFile")
def on_attachment_file_change(
    sender: type[AttachmentFile],
    instance: AttachmentFile,
    created: bool,
    **kwargs,
):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " attachment file"
    project.save()


@receiver(post_delete, sender="files.AttachmentFile")
def on_attachment_file_delete(
    sender: type[AttachmentFile], instance: AttachmentFile, **kwargs
):
    project = instance.project
    project._change_reason = "Removed attachment file"
    project.save()


@receiver(post_save, sender="announcements.Announcement")
def on_announcement_change(
    sender: type[Announcement], instance: Announcement, created: bool, **kwargs
):
    project = instance.project
    action = "Added" if created else "Updated"
    project._change_reason = action + " announcement"
    project.save()


@receiver(post_delete, sender="announcements.Announcement")
def on_announcement_delete(
    sender: type[Announcement], instance: Announcement, **kwargs
):
    project = instance.project
    project._change_reason = "Removed announcement"
    project.save()


def touch_project(project_id: int):
    """Bump `Project.updated_at` without `save()`.

    No history version, no `post_save` (so no template tab sync), and a no-op
    when the project itself is being deleted.
    """
    Project.objects.filter(pk=project_id).update(updated_at=timezone.now())


@receiver(post_save, sender="projects.ProjectTab")
@receiver(post_delete, sender="projects.ProjectTab")
def on_project_tab_change(sender: type[ProjectTab], instance: ProjectTab, **kwargs):
    touch_project(instance.project_id)


@receiver(post_save, sender="projects.ProjectTabItem")
@receiver(post_delete, sender="projects.ProjectTabItem")
def on_project_tab_item_change(
    sender: type[ProjectTabItem], instance: ProjectTabItem, **kwargs
):
    project_id = (
        ProjectTab.objects.filter(pk=instance.tab_id)
        .values_list("project_id", flat=True)
        .first()
    )
    if project_id:
        touch_project(project_id)


@receiver(post_save, sender="projects.Project")
def on_edit_project(sender, instance: Project, created, **kw):

    # if project have a template, update projects-tabs
    template = instance.template
    if template:
        sync_project_tabs.apply_async(
            ([instance.pk], list(template.tabs.all().values_list("pk", flat=True)))
        )
