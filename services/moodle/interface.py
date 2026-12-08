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

    USERS_BATCH_SIZE = 100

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

    def get_user_ids(self, usernames: list[str]) -> dict[str, int]:
        """Moodle ids of the existing users, by username."""
        users = self.call(
            "core_user_get_users_by_field", field="username", values=usernames
        )
        return {user["username"]: user["id"] for user in users}

    def create_users(self, users: list[ProjectUser]) -> dict[str, int]:
        """
        Create the Moodle accounts of users, with the integration's auth method so
        they are linked to the users when they log into Moodle. Return the Moodle
        ids by username.

        No password is set: Moodle only requires one for internal auth methods
        (e.g. manual), not for external ones like oauth2. Users log in with the
        auth method only.
        """
        created = self.call(
            "core_user_create_users",
            users=[
                {
                    "username": self.get_username(user),
                    "auth": self.integration.auth_method,
                    "firstname": user.given_name or self.get_username(user),
                    "lastname": user.family_name or "-",
                    "email": user.email,
                }
                for user in users
            ],
        )
        return {user["username"]: user["id"] for user in created}

    def get_or_create_user_ids(self, users: Iterable[ProjectUser]) -> list[int]:
        """
        Moodle ids of users. Missing Moodle accounts are created. Users are looked
        up and created by batches: one call each per batch.
        """
        users = list(users)
        moodle_ids = []
        for i in range(0, len(users), self.USERS_BATCH_SIZE):
            batch = users[i : i + self.USERS_BATCH_SIZE]
            existing = self.get_user_ids([self.get_username(user) for user in batch])
            missing = [
                user for user in batch if self.get_username(user) not in existing
            ]
            created = self.create_users(missing) if missing else {}
            moodle_ids += [*existing.values(), *created.values()]
        return moodle_ids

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
