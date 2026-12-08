import secrets
from collections.abc import Iterable
from typing import Any

import requests
from django.conf import settings

from apps.accounts.models import ProjectUser

from .exceptions import MoodleAPIError
from .models import MoodleIntegration


def flatten_params(params: Any, prefix: str = "") -> dict[str, Any]:
    """
    Flatten nested parameters in the format expected by Moodle web services:
    {"users": [{"username": "a"}]} -> {"users[0][username]": "a"}
    """
    if isinstance(params, dict):
        items = params.items()
    elif isinstance(params, list | tuple):
        items = enumerate(params)
    else:
        return {prefix: params}
    flattened = {}
    for key, value in items:
        flattened.update(
            flatten_params(value, f"{prefix}[{key}]" if prefix else str(key))
        )
    return flattened


class MoodleService:
    """
    Moodle web services REST API client for one Moodle integration.

    The token is sent in the request body, never in the URL, so it does not end up
    in logs. Users are never removed from cohorts or courses.

    Web services functions used, to allow for the token's service in Moodle:
        - core_webservice_get_site_info
        - core_user_get_users_by_field
        - core_user_create_users
        - core_cohort_get_cohorts
        - core_cohort_add_cohort_members
        - core_course_get_courses_by_field
        - enrol_manual_enrol_users
    """

    def __init__(self, integration: MoodleIntegration):
        self.integration = integration

    def call(self, function: str, **params) -> Any:
        url = f"{self.integration.base_url.rstrip('/')}/webservice/rest/server.php"
        data = {
            "wstoken": self.integration.token,
            "wsfunction": function,
            "moodlewsrestformat": "json",
            **flatten_params(params),
        }
        response = requests.post(
            url, data=data, timeout=settings.REQUESTS_DEFAULT_TIMEOUT
        )
        response.raise_for_status()
        result = response.json()
        # Moodle returns errors with a 200 status code
        if isinstance(result, dict) and "exception" in result:
            raise MoodleAPIError(result.get("errorcode", ""), result.get("message", ""))
        return result

    def get_site_info(self) -> dict:
        """Check the connection and the token."""
        return self.call("core_webservice_get_site_info")

    @staticmethod
    def get_username(user: ProjectUser) -> str:
        """Moodle username of a user: the keycloak username, i.e. the email in
        Projects. Moodle usernames must be lowercase."""
        return user.email.lower()

    def get_user_id(self, user: ProjectUser) -> int | None:
        users = self.call(
            "core_user_get_users_by_field",
            field="username",
            values=[self.get_username(user)],
        )
        return users[0]["id"] if users else None

    def create_user(self, user: ProjectUser) -> int:
        """
        Create the Moodle account of a user, with the integration's auth method so
        it is linked to the user when they log into Moodle.

        Moodle requires a password: a random one is set and never used, users log
        in with the auth method (local passwords are not allowed for oauth2).
        `createpassword` is not used because Moodle would email the user.
        """
        username = self.get_username(user)
        users = self.call(
            "core_user_create_users",
            users=[
                {
                    "username": username,
                    "auth": self.integration.auth_method,
                    "password": f"{secrets.token_urlsafe(32)}Aa1!",
                    "firstname": user.given_name or username,
                    "lastname": user.family_name or "-",
                    "email": user.email,
                }
            ],
        )
        return users[0]["id"]

    def get_or_create_user_id(self, user: ProjectUser) -> int:
        """Moodle id of a user. The Moodle account is created if it does not
        exist."""
        return self.get_user_id(user) or self.create_user(user)

    def get_cohorts(self, cohort_ids: Iterable[int]) -> list[dict]:
        return self.call("core_cohort_get_cohorts", cohortids=list(cohort_ids))

    def add_cohort_members(self, cohort_id: int, user_ids: Iterable[int]) -> None:
        """Add users to a cohort. Users already in the cohort are ignored by
        Moodle."""
        user_ids = list(user_ids)
        if not user_ids:
            return
        self.call(
            "core_cohort_add_cohort_members",
            members=[
                {
                    "cohorttype": {"type": "id", "value": cohort_id},
                    "usertype": {"type": "id", "value": user_id},
                }
                for user_id in user_ids
            ],
        )

    def get_courses(self, course_ids: Iterable[int]) -> list[dict]:
        result = self.call(
            "core_course_get_courses_by_field",
            field="ids",
            value=",".join(str(course_id) for course_id in course_ids),
        )
        return result.get("courses", [])

    def enrol_users(
        self, course_id: int, user_ids: Iterable[int], role_id: int
    ) -> None:
        """Enrol users in a course with the manual enrolment method, which must be
        enabled in the course. Enrolling an enrolled user again does not fail."""
        user_ids = list(user_ids)
        if not user_ids:
            return
        self.call(
            "enrol_manual_enrol_users",
            enrolments=[
                {"roleid": role_id, "userid": user_id, "courseid": course_id}
                for user_id in user_ids
            ],
        )
