from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from apps.accounts.models import PeopleGroup, ProjectUser

from .models import MoodleCohort, MoodleCourse
from .tasks import (
    sync_moodle_cohort_members,
    sync_moodle_course_members,
    sync_user_moodle_people_groups,
)


@receiver(m2m_changed, sender=ProjectUser.groups.through)
def sync_moodle_on_groups_change(sender, instance, action, reverse, pk_set, **kwargs):
    """Add users to the Moodle cohorts and courses of the people groups they are
    added to, from either side of the relation (user.groups or group.users)."""
    if action != "post_add" or not pk_set:
        return

    if reverse:  # instance is a Group
        group_ids, user_ids = [instance.pk], list(pk_set)
    else:  # instance is a ProjectUser
        group_ids, user_ids = list(pk_set), [instance.pk]

    people_group_ids = list(
        PeopleGroup.objects.filter(
            groups__data__content_type=ContentType.objects.get_for_model(PeopleGroup),
            groups__id__in=group_ids,
        )
        .filter(
            Q(moodle_cohorts__integration__enabled=True)
            | Q(moodle_courses__integration__enabled=True)
        )
        .values_list("id", flat=True)
        .distinct()
    )
    if not people_group_ids:
        return

    def _sync():
        for user_id in user_ids:
            sync_user_moodle_people_groups.delay(user_id, people_group_ids)

    transaction.on_commit(_sync)


@receiver(m2m_changed, sender=MoodleCohort.people_groups.through)
def sync_moodle_cohort_on_link(sender, instance, action, reverse, pk_set, **kwargs):
    """Add the members of the people groups linked to a cohort, from either side
    of the relation (cohort.people_groups or people_group.moodle_cohorts)."""
    if action != "post_add" or not pk_set:
        return
    if reverse:  # instance is a PeopleGroup, pk_set are cohorts
        links = [(cohort_id, [instance.pk]) for cohort_id in pk_set]
    else:  # instance is a cohort, pk_set are people groups
        links = [(instance.pk, list(pk_set))]

    def _sync():
        for cohort_id, people_group_ids in links:
            sync_moodle_cohort_members.delay(cohort_id, people_group_ids)

    transaction.on_commit(_sync)


@receiver(m2m_changed, sender=MoodleCourse.people_groups.through)
def sync_moodle_course_on_link(sender, instance, action, reverse, pk_set, **kwargs):
    """Enrol the members of the people groups linked to a course, from either side
    of the relation (course.people_groups or people_group.moodle_courses)."""
    if action != "post_add" or not pk_set:
        return
    if reverse:  # instance is a PeopleGroup, pk_set are courses
        links = [(course_id, [instance.pk]) for course_id in pk_set]
    else:  # instance is a course, pk_set are people groups
        links = [(instance.pk, list(pk_set))]

    def _sync():
        for course_id, people_group_ids in links:
            sync_moodle_course_members.delay(course_id, people_group_ids)

    transaction.on_commit(_sync)
