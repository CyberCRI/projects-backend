from io import StringIO
from unittest.mock import call, patch

from django.core.management import call_command

from apps.accounts.factories import PeopleGroupFactory, UserFactory
from apps.commons.test import JwtAPITestCase
from apps.projects.factories import ProjectFactory
from services.moodle.enums import MoodleRole
from services.moodle.factories import (
    MoodleCohortFactory,
    MoodleCourseFactory,
    MoodleIntegrationFactory,
)
from services.moodle.tasks import (
    _sync_moodle_cohort_members,
    _sync_moodle_course_members,
    _sync_user_moodle_people_groups,
)


@patch("services.moodle.signals.sync_moodle_course_members.delay")
@patch("services.moodle.signals.sync_moodle_cohort_members.delay")
@patch("services.moodle.signals.sync_user_moodle_people_groups.delay")
class MoodleSignalsTestCase(JwtAPITestCase):
    """Which sync tasks are triggered by which changes. Moodle is not called."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.people_group = PeopleGroupFactory()
        cls.cohort = MoodleCohortFactory()
        cls.cohort.people_groups.add(cls.people_group)

    def test_add_to_people_group(self, mocked_user, mocked_cohort, mocked_course):
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(self.people_group.get_leaders())
        mocked_user.assert_called_once_with(user.id, [self.people_group.id])

    def test_reverse_add(self, mocked_user, mocked_cohort, mocked_course):
        users = UserFactory.create_batch(2)
        with self.captureOnCommitCallbacks(execute=True):
            self.people_group.get_members().users.add(*users)
        mocked_user.assert_has_calls(
            [call(user.id, [self.people_group.id]) for user in users], any_order=True
        )

    def test_no_sync_on_remove(self, mocked_user, mocked_cohort, mocked_course):
        user = UserFactory(groups=[self.people_group.get_members()])
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.remove(self.people_group.get_members())
            user.groups.clear()
        mocked_user.assert_not_called()

    def test_no_sync_without_moodle_link(
        self, mocked_user, mocked_cohort, mocked_course
    ):
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(PeopleGroupFactory().get_members())
        mocked_user.assert_not_called()

    def test_no_sync_for_disabled_integration(
        self, mocked_user, mocked_cohort, mocked_course
    ):
        people_group = PeopleGroupFactory()
        cohort = MoodleCohortFactory(integration__enabled=False)
        cohort.people_groups.add(people_group)
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(people_group.get_members())
        mocked_user.assert_not_called()

    def test_no_sync_for_project_groups(
        self, mocked_user, mocked_cohort, mocked_course
    ):
        project = ProjectFactory()
        self.people_group.groups.add(project.get_members())
        user = UserFactory()
        with self.captureOnCommitCallbacks(execute=True):
            user.groups.add(project.get_members())
        mocked_user.assert_not_called()

    def test_link_cohort(self, mocked_user, mocked_cohort, mocked_course):
        people_groups = PeopleGroupFactory.create_batch(2)
        cohort = MoodleCohortFactory()
        with self.captureOnCommitCallbacks(execute=True):
            cohort.people_groups.add(*people_groups)
        mocked_cohort.assert_called_once()
        cohort_id, people_group_ids = mocked_cohort.call_args.args
        self.assertEqual(cohort_id, cohort.id)
        # The ids come from a set, their order is not guaranteed
        self.assertCountEqual(
            people_group_ids, [people_group.id for people_group in people_groups]
        )

    def test_link_course_reverse(self, mocked_user, mocked_cohort, mocked_course):
        people_group = PeopleGroupFactory()
        course = MoodleCourseFactory()
        with self.captureOnCommitCallbacks(execute=True):
            people_group.moodle_courses.add(course)
        mocked_course.assert_called_once_with(course.id, [people_group.id])

    def test_no_sync_on_unlink(self, mocked_user, mocked_cohort, mocked_course):
        with self.captureOnCommitCallbacks(execute=True):
            self.cohort.people_groups.remove(self.people_group)
        mocked_cohort.assert_not_called()


@patch("services.moodle.tasks.MoodleService.enrol_users")
@patch("services.moodle.tasks.MoodleService.add_cohort_members")
@patch(
    "services.moodle.tasks.MoodleService.get_or_create_user_ids",
    side_effect=lambda users: [100 + user.id for user in users],
)
class MoodleSyncTasksTestCase(JwtAPITestCase):
    """Moodle calls made by the sync tasks. MoodleService is mocked."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.integration = MoodleIntegrationFactory()
        cls.people_group = PeopleGroupFactory()
        cls.cohort = MoodleCohortFactory(integration=cls.integration)
        cls.course = MoodleCourseFactory(
            integration=cls.integration, role_id=MoodleRole.EDITING_TEACHER
        )
        cls.cohort.people_groups.add(cls.people_group)
        cls.course.people_groups.add(cls.people_group)

    def test_sync_user(self, mocked_users, mocked_cohort, mocked_enrol):
        user = UserFactory(groups=[self.people_group.get_managers()])
        _sync_user_moodle_people_groups(user.id, [self.people_group.id])
        mocked_users.assert_called_once_with([user])
        mocked_cohort.assert_called_once_with(self.cohort.moodle_id, [100 + user.id])
        mocked_enrol.assert_called_once_with(
            self.course.moodle_id, [100 + user.id], MoodleRole.EDITING_TEACHER
        )

    def test_sync_user_once_per_integration(
        self, mocked_users, mocked_cohort, mocked_enrol
    ):
        other_people_group = PeopleGroupFactory()
        other_cohort = MoodleCohortFactory(integration=self.integration)
        other_cohort.people_groups.add(other_people_group)
        other_integration_cohort = MoodleCohortFactory()
        other_integration_cohort.people_groups.add(other_people_group)
        user = UserFactory(
            groups=[self.people_group.get_members(), other_people_group.get_members()]
        )
        _sync_user_moodle_people_groups(
            user.id, [self.people_group.id, other_people_group.id]
        )
        self.assertEqual(mocked_users.call_count, 2)
        self.assertEqual(
            {c.args[0] for c in mocked_cohort.call_args_list},
            {
                self.cohort.moodle_id,
                other_cohort.moodle_id,
                other_integration_cohort.moodle_id,
            },
        )

    def test_sync_user_not_member_anymore(
        self, mocked_users, mocked_cohort, mocked_enrol
    ):
        user = UserFactory()
        _sync_user_moodle_people_groups(user.id, [self.people_group.id])
        mocked_users.assert_not_called()

    def test_sync_user_project_role_only(
        self, mocked_users, mocked_cohort, mocked_enrol
    ):
        project = ProjectFactory()
        self.people_group.groups.add(project.get_members())
        user = UserFactory(groups=[project.get_members()])
        _sync_user_moodle_people_groups(user.id, [self.people_group.id])
        mocked_users.assert_not_called()

    def test_sync_user_disabled_integration(
        self, mocked_users, mocked_cohort, mocked_enrol
    ):
        people_group = PeopleGroupFactory()
        cohort = MoodleCohortFactory(integration__enabled=False)
        cohort.people_groups.add(people_group)
        user = UserFactory(groups=[people_group.get_members()])
        _sync_user_moodle_people_groups(user.id, [people_group.id])
        mocked_users.assert_not_called()

    def test_sync_cohort_members(self, mocked_users, mocked_cohort, mocked_enrol):
        members = [
            UserFactory(groups=[self.people_group.get_leaders()]),
            UserFactory(groups=[self.people_group.get_members()]),
        ]
        UserFactory()  # Not a member
        _sync_moodle_cohort_members(self.cohort.id, [self.people_group.id])
        self.assertEqual(set(mocked_users.call_args.args[0]), set(members))
        self.assertEqual(
            sorted(mocked_cohort.call_args.args[1]),
            sorted(100 + user.id for user in members),
        )

    def test_sync_course_members(self, mocked_users, mocked_cohort, mocked_enrol):
        member = UserFactory(groups=[self.people_group.get_members()])
        _sync_moodle_course_members(self.course.id, [self.people_group.id])
        mocked_enrol.assert_called_once_with(
            self.course.moodle_id, [100 + member.id], MoodleRole.EDITING_TEACHER
        )

    def test_sync_members_no_call_without_members(
        self, mocked_users, mocked_cohort, mocked_enrol
    ):
        _sync_moodle_cohort_members(self.cohort.id, [PeopleGroupFactory().id])
        mocked_users.assert_not_called()
        mocked_cohort.assert_not_called()

    def test_sync_moodle_command(self, mocked_users, mocked_cohort, mocked_enrol):
        member = UserFactory(groups=[self.people_group.get_members()])
        disabled_cohort = MoodleCohortFactory(integration__enabled=False)
        disabled_cohort.people_groups.add(self.people_group)
        call_command("sync_moodle", stdout=StringIO())
        mocked_cohort.assert_called_once_with(self.cohort.moodle_id, [100 + member.id])
        mocked_enrol.assert_called_once_with(
            self.course.moodle_id, [100 + member.id], MoodleRole.EDITING_TEACHER
        )
