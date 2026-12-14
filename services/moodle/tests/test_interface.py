from unittest.mock import Mock, patch

from django.test import TestCase

from apps.accounts.factories import UserFactory
from services.moodle.enums import MoodleRole
from services.moodle.exceptions import MoodleAPIError
from services.moodle.factories import MoodleIntegrationFactory
from services.moodle.interface import MoodleService, flatten_params


def moodle_response(json_data):
    return Mock(json=Mock(return_value=json_data), raise_for_status=Mock())


class FlattenParamsTestCase(TestCase):
    def test_flatten_params(self):
        self.assertEqual(
            flatten_params(
                {
                    "field": "username",
                    "values": ["a", "b"],
                    "users": [{"username": "a", "type": {"id": 1}}],
                }
            ),
            {
                "field": "username",
                "values[0]": "a",
                "values[1]": "b",
                "users[0][username]": "a",
                "users[0][type][id]": 1,
            },
        )


@patch("services.moodle.interface.requests.post")
class MoodleServiceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.integration = MoodleIntegrationFactory(
            base_url="https://moodle.example.com/", auth_method="oauth2"
        )

    def setUp(self):
        super().setUp()
        self.service = MoodleService(self.integration)

    def test_call(self, mocked_post):
        mocked_post.return_value = moodle_response({"sitename": "Moodle"})
        self.assertEqual(self.service.get_site_info(), {"sitename": "Moodle"})
        url = mocked_post.call_args.args[0]
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(url, "https://moodle.example.com/webservice/rest/server.php")
        self.assertNotIn(self.integration.token, url)
        self.assertEqual(data["wstoken"], self.integration.token)
        self.assertEqual(data["wsfunction"], "core_webservice_get_site_info")
        self.assertEqual(data["moodlewsrestformat"], "json")

    def test_call_error(self, mocked_post):
        mocked_post.return_value = moodle_response(
            {"exception": "x", "errorcode": "invalidtoken", "message": "Invalid token"}
        )
        with self.assertRaises(MoodleAPIError) as context:
            self.service.get_site_info()
        self.assertEqual(context.exception.error_code, "invalidtoken")

    def test_get_or_create_user_ids(self, mocked_post):
        existing = UserFactory(email="John.Doe@Example.com")
        new = UserFactory(email="Jane.Doe@Example.com", given_name="", family_name="")
        mocked_post.side_effect = [
            moodle_response([{"id": 12, "username": "john.doe@example.com"}]),
            moodle_response([{"id": 13, "username": "jane.doe@example.com"}]),
        ]
        self.assertEqual(
            sorted(self.service.get_or_create_user_ids([existing, new])), [12, 13]
        )
        self.assertEqual(mocked_post.call_count, 2)
        lookup = mocked_post.call_args_list[0].kwargs["data"]
        self.assertEqual(lookup["wsfunction"], "core_user_get_users_by_field")
        self.assertEqual(lookup["field"], "username")
        self.assertEqual(lookup["values[0]"], "john.doe@example.com")
        self.assertEqual(lookup["values[1]"], "jane.doe@example.com")
        # Only the missing user is created
        create = mocked_post.call_args_list[1].kwargs["data"]
        self.assertEqual(create["wsfunction"], "core_user_create_users")
        self.assertEqual(create["users[0][username]"], "jane.doe@example.com")
        self.assertEqual(create["users[0][auth]"], "oauth2")
        self.assertEqual(create["users[0][email]"], "Jane.Doe@Example.com")
        self.assertTrue(create["users[0][firstname]"])
        self.assertTrue(create["users[0][lastname]"])
        self.assertNotIn("users[0][password]", create)
        self.assertNotIn("users[0][createpassword]", create)
        self.assertNotIn("users[1][username]", create)

    def test_get_or_create_user_ids_all_existing(self, mocked_post):
        user = UserFactory(email="john.doe@example.com")
        mocked_post.return_value = moodle_response(
            [{"id": 12, "username": "john.doe@example.com"}]
        )
        self.assertEqual(self.service.get_or_create_user_ids([user]), [12])
        mocked_post.assert_called_once()

    def test_get_or_create_user_ids_batches(self, mocked_post):
        def lookup(url, data, timeout):
            # All users exist in Moodle
            usernames = [v for k, v in data.items() if k.startswith("values[")]
            return moodle_response(
                [{"id": i, "username": u} for i, u in enumerate(usernames)]
            )

        mocked_post.side_effect = lookup
        users = UserFactory.create_batch(3)
        with patch.object(MoodleService, "USERS_BATCH_SIZE", 2):
            self.assertEqual(len(self.service.get_or_create_user_ids(users)), 3)
        # One lookup per batch
        self.assertEqual(mocked_post.call_count, 2)

    def test_add_cohort_members(self, mocked_post):
        mocked_post.return_value = moodle_response({"warnings": []})
        self.service.add_cohort_members(3, [7, 8])
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(data["wsfunction"], "core_cohort_add_cohort_members")
        for i, user_id in enumerate([7, 8]):
            self.assertEqual(data[f"members[{i}][cohorttype][type]"], "id")
            self.assertEqual(data[f"members[{i}][cohorttype][value]"], 3)
            self.assertEqual(data[f"members[{i}][usertype][type]"], "id")
            self.assertEqual(data[f"members[{i}][usertype][value]"], user_id)

    def test_enrol_users(self, mocked_post):
        mocked_post.return_value = moodle_response(None)
        self.service.enrol_users(5, [7, 8], role_id=MoodleRole.STUDENT)
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(data["wsfunction"], "enrol_manual_enrol_users")
        for i, user_id in enumerate([7, 8]):
            self.assertEqual(data[f"enrolments[{i}][roleid]"], MoodleRole.STUDENT)
            self.assertEqual(data[f"enrolments[{i}][userid]"], user_id)
            self.assertEqual(data[f"enrolments[{i}][courseid]"], 5)

    def test_no_call_without_users(self, mocked_post):
        self.service.add_cohort_members(3, [])
        self.service.enrol_users(5, [], role_id=MoodleRole.STUDENT)
        mocked_post.assert_not_called()
