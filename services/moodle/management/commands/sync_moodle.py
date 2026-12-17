from django.core.management.base import BaseCommand

from services.moodle.models import MoodleCohort, MoodleCourse
from services.moodle.tasks import (
    _sync_moodle_cohort_members,
    _sync_moodle_course_members,
)


class Command(BaseCommand):
    help = (
        "Add the members of the people groups linked to Moodle cohorts and courses "
        "of enabled integrations to these cohorts and courses. Nobody is removed."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--integration",
            nargs="*",
            type=int,
            default=[],
            help="Only sync these integration ids.",
        )

    def handle(self, *args, **options):
        cohorts = MoodleCohort.objects.filter(integration__enabled=True)
        courses = MoodleCourse.objects.filter(integration__enabled=True)
        if options["integration"]:
            cohorts = cohorts.filter(integration__in=options["integration"])
            courses = courses.filter(integration__in=options["integration"])

        for cohort in cohorts.select_related("integration"):
            people_group_ids = list(cohort.people_groups.values_list("id", flat=True))
            if people_group_ids:
                self.stdout.write(f"Syncing cohort {cohort}")
                _sync_moodle_cohort_members(cohort.id, people_group_ids)

        for course in courses.select_related("integration"):
            people_group_ids = list(course.people_groups.values_list("id", flat=True))
            if people_group_ids:
                self.stdout.write(f"Syncing course {course}")
                _sync_moodle_course_members(course.id, people_group_ids)

        self.stdout.write(self.style.SUCCESS("Done"))
