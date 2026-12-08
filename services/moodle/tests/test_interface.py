from unittest.mock import Mock, patch

from django.test import TestCase

from apps.accounts.factories import UserFactory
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

    def test_get_or_create_user_id_existing_moodle_user(self, mocked_post):
        user = UserFactory(email="John.Doe@Example.com")
        mocked_post.return_value = moodle_response([{"id": 12}])
        self.assertEqual(self.service.get_or_create_user_id(user), 12)
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(data["wsfunction"], "core_user_get_users_by_field")
        self.assertEqual(data["values[0]"], "john.doe@example.com")
        mocked_post.assert_called_once()

    def test_get_or_create_user_id_new_moodle_user(self, mocked_post):
        user = UserFactory(email="John.Doe@Example.com", given_name="", family_name="")
        mocked_post.side_effect = [
            moodle_response([]),
            moodle_response([{"id": 13, "username": "john.doe@example.com"}]),
        ]
        self.assertEqual(self.service.get_or_create_user_id(user), 13)
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(data["wsfunction"], "core_user_create_users")
        self.assertEqual(data["users[0][username]"], "john.doe@example.com")
        self.assertEqual(data["users[0][auth]"], "oauth2")
        self.assertEqual(data["users[0][email]"], "John.Doe@Example.com")
        self.assertTrue(data["users[0][firstname]"])
        self.assertTrue(data["users[0][lastname]"])
        self.assertTrue(data["users[0][password]"])
        self.assertNotIn("users[0][createpassword]", data)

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
        self.service.enrol_users(5, [7, 8], role_id=5)
        data = mocked_post.call_args.kwargs["data"]
        self.assertEqual(data["wsfunction"], "enrol_manual_enrol_users")
        for i, user_id in enumerate([7, 8]):
            self.assertEqual(data[f"enrolments[{i}][roleid]"], 5)
            self.assertEqual(data[f"enrolments[{i}][userid]"], user_id)
            self.assertEqual(data[f"enrolments[{i}][courseid]"], 5)

    def test_no_call_without_users(self, mocked_post):
        self.service.add_cohort_members(3, [])
        self.service.enrol_users(5, [], role_id=5)
        mocked_post.assert_not_called()
