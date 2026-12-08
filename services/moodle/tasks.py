import requests
from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from apps.accounts.models import PeopleGroup, ProjectUser
from projects.celery import app

from .exceptions import MoodleAPIError
from .interface import MoodleService
from .models import MoodleCohort, MoodleCourse, MoodleIntegration

MOODLE_RETRY_OPTIONS = {
    "autoretry_for": (requests.RequestException, MoodleAPIError),
    "retry_backoff": True,
    "max_retries": 5,
}

# Users are only added to Moodle cohorts and courses, never removed. All the
# operations are idempotent, so a task can be retried entirely.


@app.task(
    name="services.moodle.tasks.sync_user_moodle_people_groups",
    **MOODLE_RETRY_OPTIONS,
)
def sync_user_moodle_people_groups(user_id: int, people_group_ids: list[int]):
    _sync_user_moodle_people_groups(user_id, people_group_ids)


def _sync_user_moodle_people_groups(user_id: int, people_group_ids: list[int]):
    """
    Add a user to the Moodle cohorts and courses linked to the given people
    groups, for the people groups they still have a role in.
    """
    user = ProjectUser.objects.filter(id=user_id).first()
    if not user:
        return
    people_group_ids = list(
        PeopleGroup.objects.filter(
            id__in=people_group_ids,
            groups__data__content_type=ContentType.objects.get_for_model(PeopleGroup),
            groups__users=user,
        ).values_list("id", flat=True)
    )
    if not people_group_ids:
        return
    integrations = MoodleIntegration.objects.filter(
        Q(cohorts__people_groups__in=people_group_ids)
        | Q(courses__people_groups__in=people_group_ids),
        enabled=True,
    ).distinct()
    for integration in integrations:
        service = MoodleService(integration)
        moodle_user_ids = service.get_or_create_user_ids([user])
        cohorts = integration.cohorts.filter(people_groups__in=people_group_ids)
        for cohort in cohorts.distinct():
            service.add_cohort_members(cohort.moodle_id, moodle_user_ids)
        courses = integration.courses.filter(people_groups__in=people_group_ids)
        for course in courses.distinct():
            service.enrol_users(course.moodle_id, moodle_user_ids, course.role_id)


@app.task(
    name="services.moodle.tasks.sync_moodle_cohort_members",
    **MOODLE_RETRY_OPTIONS,
)
def sync_moodle_cohort_members(cohort_id: int, people_group_ids: list[int]):
    _sync_moodle_cohort_members(cohort_id, people_group_ids)


def _sync_moodle_cohort_members(cohort_id: int, people_group_ids: list[int]):
    """Add the members of the given people groups to a Moodle cohort."""
    cohort = (
        MoodleCohort.objects.filter(id=cohort_id, integration__enabled=True)
        .select_related("integration")
        .first()
    )
    users = ProjectUser.objects.filter(
        groups__data__content_type=ContentType.objects.get_for_model(PeopleGroup),
        groups__people_groups__in=people_group_ids,
    ).distinct()
    if not cohort or not users.exists():
        return
    service = MoodleService(cohort.integration)
    service.add_cohort_members(cohort.moodle_id, service.get_or_create_user_ids(users))


@app.task(
    name="services.moodle.tasks.sync_moodle_course_members",
    **MOODLE_RETRY_OPTIONS,
)
def sync_moodle_course_members(course_id: int, people_group_ids: list[int]):
    _sync_moodle_course_members(course_id, people_group_ids)


def _sync_moodle_course_members(course_id: int, people_group_ids: list[int]):
    """Enrol the members of the given people groups in a Moodle course."""
    course = (
        MoodleCourse.objects.filter(id=course_id, integration__enabled=True)
        .select_related("integration")
        .first()
    )
    users = ProjectUser.objects.filter(
        groups__data__content_type=ContentType.objects.get_for_model(PeopleGroup),
        groups__people_groups__in=people_group_ids,
    ).distinct()
    if not course or not users.exists():
        return
    service = MoodleService(course.integration)
    service.enrol_users(
        course.moodle_id, service.get_or_create_user_ids(users), course.role_id
    )
