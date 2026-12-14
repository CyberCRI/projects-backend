import logging
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime

from babel.dates import format_date, format_time
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models, transaction
from django.http import Http404
from keycloak import KeycloakAdmin
from keycloak.exceptions import (
    KeycloakAuthenticationError,
    KeycloakDeleteError,
    KeycloakGetError,
    KeycloakPutError,
    raise_error_from_response,
)

from apps.accounts.models import PeopleGroup, ProjectUser
from apps.accounts.utils import get_default_group, get_superadmins_group
from apps.emailing.utils import render_message, send_email
from apps.organizations.models import Organization

from .exceptions import (
    InvalidKeycloakEmailTypeError,
    KeycloakApiAuthenticationError,
    MissingRedirectUriError,
    RemoteKeycloakAccountNotFound,
)
from .models import KeycloakAccount

logger = logging.getLogger(__name__)


@dataclass
class KeycloakGroupInfo:
    is_administrator: bool
    organizations: models.QuerySet[Organization]
    people_groups: models.QuerySet[PeopleGroup]


class KeycloakService:
    """
    Keycloak API service.
    """

    class EmailType(models.TextChoices):
        """
        Types of emails sent to users.
        """

        INVITATION = "invitation"
        ADMIN_CREATED = "admin_created"
        FORCE_RESET_PASSWORD = "force_reset_password"
        RESET_PASSWORD = "reset_password"

    @classmethod
    def service(cls, **kwargs):
        return KeycloakAdmin(
            server_url=settings.KEYCLOAK_SERVER_URL,
            realm_name=settings.KEYCLOAK_REALM,
            client_id=settings.KEYCLOAK_CLIENT_ID,
            client_secret_key=settings.KEYCLOAK_CLIENT_SECRET,
            verify=True,
            **kwargs,
        )

    @classmethod
    def get_token_for_user(cls, username: str, password: str):
        try:
            service = cls.service(username=username, password=password)
            service.connection.get_token()
            return service.connection.token
        except KeycloakAuthenticationError as err:
            raise KeycloakApiAuthenticationError from err

    @classmethod
    def get_user(cls, keycloak_id: str):
        return cls.service().get_user(keycloak_id)

    @classmethod
    def get_users(cls, **kwargs):
        return cls.service().get_users(kwargs)

    @classmethod
    def _create_user(cls, keycloak_data: dict[str, str | bool]):
        """
        keycloak_data should respect the following structure :
        keycloak_data = {
            "email": "foo.bar@personalmail.com",
            "username": "foo.bar@primaryemail.com",
            "firstName": "foo",
            "lastName": "bar",
        }
        """
        return cls.service().create_user(payload=keycloak_data, exist_ok=False)

    @classmethod
    def create_user(
        cls,
        user: ProjectUser,
        password: str | None = None,
        email_verified: bool = False,
    ) -> KeycloakAccount:
        email = user.personal_email if hasattr(user, "google_account") else user.email
        payload = {
            "enabled": True,
            "emailVerified": email_verified,
            "email": email,
            "username": user.email,
            "firstName": user.given_name,
            "lastName": user.family_name,
            "attributes": {"locale": [user.language]},
            "requiredActions": [],
        }

        if not email_verified:
            payload["requiredActions"] = ["VERIFY_EMAIL"]
        if password:
            payload["credentials"] = [{"type": "password", "value": password}]
        else:
            payload["requiredActions"] += ["UPDATE_PASSWORD"]
        keycloak_id = cls._create_user(payload)
        return KeycloakAccount.objects.create(
            keycloak_id=keycloak_id,
            username=payload["username"],
            email=payload["email"],
            user=user,
        )

    @classmethod
    def get_user_execute_actions_link(
        cls,
        keycloak_account: KeycloakAccount,
        email_type: str,
        actions: list[str],
        redirect_uri: str,
    ) -> str:
        """
        Get the link to execute actions on a user from the custom endpoint created in Keycloak.

        response example:
        {
            "lifespan": 43200,
            "email_type": "invitation",
            "link": "http://lpi-keycloak.org/realms/lp/login-actions/action-token?key=abcde",
            "expiration": 1701311686,
            "redirect_uri": "https://projects.learningplanetinstitute.org",
            "actions": ["UPDATE_PASSWORD", "VERIFY_EMAIL"],
            "client_id": "projects-frontend"
        }
        """
        if settings.ENVIRONMENT == "test":
            return {}
        if email_type not in cls.EmailType.values:
            raise InvalidKeycloakEmailTypeError(email_type)
        service = cls.service()
        url = (
            f"realms/{settings.KEYCLOAK_REALM}/custom/user/{keycloak_account.keycloak_id}/execute-actions-token/"
            f"?client_id={settings.KEYCLOAK_FRONTEND_CLIENT_ID}"
            f"&email_type={email_type}"
            f"&actions={','.join(actions)}"
            f"&redirect_uri={redirect_uri}"
        )
        data_raw = service.connection.raw_get(url)
        return raise_error_from_response(data_raw, KeycloakGetError)

    @classmethod
    def format_execute_action_link_for_template(
        cls,
        link: dict[str, int | str],
        keycloak_account: KeycloakAccount,
        organization: Organization | None = None,
    ) -> dict[str, int | str]:
        """
        Format the link response from Keycloak to be used in an email template.
        """
        link["expiration_date"] = format_date(
            datetime.fromtimestamp(link["expiration"]).astimezone(),
            format="full",
            locale=keycloak_account.user.language,
        )
        link["expiration_time"] = format_time(
            datetime.fromtimestamp(link["expiration"]).astimezone(),
            format="short",
            locale=keycloak_account.user.language,
        )
        if organization:
            link["refresh_link"] = (
                f"{settings.PUBLIC_URL}"
                + f"/v1/user/{keycloak_account.keycloak_id}/refresh-keycloak-actions-link"
                + f"/?organization={organization.code}"
                + f"&email_type={link['email_type']}"
            )
        return link

    @classmethod
    def send_email(
        cls,
        keycloak_account: KeycloakAccount,
        email_type: str,
        actions: list[str] | None = None,
        redirect_organization_code: str = "DEFAULT",
        redirect_uri: str = "",
    ) -> bool:
        """
        Send an email to a user to execute actions on his account.

        There are 3 types of emails:
            - INVITATION: sent when a user creates an account on the platform using an invitation link
            - ADMIN_CREATED: sent when an administrator creates an account for a user
            - RESET_PASSWORD: sent when a user wants to reset his password
            - FORCE_RESET_PASSWORD: sent when an administrator wants to force a user to reset his password

        The email contains a link to execute actions on the user account.

        It also contains a link to ask for a new email if the user did not complete the actions on time.
        This will send the same type of email with all the actions currently required, even if some of them
        were not required at the time of the first email.

        Arguments:
            - user: the user to send the email to
            - email_type: the type of email to send
            - actions: the actions to execute on the user account
                - If none is provided, only the currently required actions retrieved from Keycloak will be used
                - if some actions are provided, they will be added to the currently required actions
            - redirect_organization_code: the code of the organization to redirect the user to after
                executing the actions
            - redirect_uri: If given, takes over redirect_organization_code

        Returns:
            - True if the email was sent successfully
            - False if the email was not sent because no action was required
        """
        if email_type not in cls.EmailType.values:
            raise InvalidKeycloakEmailTypeError(email_type)
        keycloak_user = cls.get_user(keycloak_account.keycloak_id)
        if not actions:
            actions = keycloak_user.get("requiredActions", [])
        else:
            actions = list(set(actions + keycloak_user.get("requiredActions", [])))
            cls._update_user(
                keycloak_id=keycloak_account.keycloak_id,
                payload={"requiredActions": actions},
            )
        if len(actions) == 0:
            return False
        user = keycloak_account.user
        organization = Organization.objects.get(code=redirect_organization_code)
        link = cls.get_user_execute_actions_link(
            keycloak_account,
            email_type,
            actions,
            redirect_uri or organization.website_url,
        )
        link = cls.format_execute_action_link_for_template(
            link, keycloak_account, organization
        )
        subject, _ = render_message(
            f"{email_type}/object",
            user.language,
            user=user,
            organization=organization,
        )
        text, html = render_message(
            f"{email_type}/mail",
            user.language,
            user=user,
            contact_email=keycloak_account.email,
            organization=organization,
            link=link,
        )
        send_email(subject, text, [keycloak_account.email], html_content=html)
        return True

    @classmethod
    def send_reset_password_email(
        cls, keycloak_account: KeycloakAccount, redirect_uri: str
    ):
        if not redirect_uri:
            raise MissingRedirectUriError
        try:
            keycloak_user = cls.get_user(keycloak_account.keycloak_id)
        except KeycloakGetError:
            raise Http404() from None
        actions = list(
            set(["UPDATE_PASSWORD"] + keycloak_user.get("requiredActions", []))
        )
        user = keycloak_account.user
        link = cls.get_user_execute_actions_link(
            keycloak_account,
            cls.EmailType.RESET_PASSWORD,
            actions,
            redirect_uri,
        )
        link = cls.format_execute_action_link_for_template(link, keycloak_account)
        subject, _ = render_message(
            f"{cls.EmailType.RESET_PASSWORD}/object", user.language, user=user
        )
        text, html = render_message(
            f"{cls.EmailType.RESET_PASSWORD}/mail",
            user.language,
            user=user,
            link=link,
        )
        send_email(subject, text, [keycloak_account.email], html_content=html)
        return True

    @classmethod
    def get_user_groups(cls, keycloak_account: KeycloakAccount) -> list[dict[str, str]]:
        return cls.service().get_user_groups(keycloak_account.keycloak_id)

    @classmethod
    def _get_group(cls, path: str) -> dict | None:
        try:
            return cls.service().get_group_by_path(path)
        except KeycloakGetError:
            return None

    @classmethod
    def _get_or_create_group(cls, path: str) -> dict:
        """
        Get or create a keycloak group from its path, creating missing parents.

        Keycloak groups are never deleted from Projects: they might be used by
        other applications.
        """
        group = cls._get_group(path)
        if group:
            return group
        parent_path, _, name = path.rstrip("/").rpartition("/")
        parent = cls._get_or_create_group(parent_path) if parent_path else None
        service = cls.service()
        service.create_group(
            {"name": name, "path": path},
            parent=parent["id"] if parent else None,
            skip_exists=True,
        )
        return service.get_group_by_path(path)

    @classmethod
    def _add_users_to_group(
        cls, keycloak_accounts: Iterable[KeycloakAccount], path: str
    ) -> None:
        """
        Add several users to a group. The current members are listed once so only
        missing users are added: use it for bulk operations.
        """
        group = cls._get_or_create_group(path)
        service = cls.service()
        member_ids = {
            member["id"]
            for member in service.get_group_members(
                group["id"], {"briefRepresentation": True}
            )
        }
        for keycloak_account in keycloak_accounts:
            if str(keycloak_account.keycloak_id) in member_ids:
                continue
            with suppress(KeycloakPutError):
                service.group_user_add(
                    user_id=keycloak_account.keycloak_id, group_id=group["id"]
                )

    @classmethod
    def _add_user_to_group(cls, keycloak_account: KeycloakAccount, path: str) -> None:
        group = cls._get_or_create_group(path)
        with suppress(KeycloakPutError):
            cls.service().group_user_add(
                user_id=keycloak_account.keycloak_id, group_id=group["id"]
            )

    @classmethod
    def _remove_user_from_group(
        cls, keycloak_account: KeycloakAccount, path: str
    ) -> None:
        # Nothing to remove if the group does not exist: do not create it
        group = cls._get_group(path)
        if not group:
            return
        with suppress(KeycloakDeleteError):
            cls.service().group_user_remove(
                user_id=keycloak_account.keycloak_id, group_id=group["id"]
            )

    @staticmethod
    def get_organization_path(organization: Organization) -> str:
        return f"/organizations/{organization.code}"

    @classmethod
    def get_organization_group(cls, organization: Organization) -> dict | None:
        return cls._get_group(cls.get_organization_path(organization))

    @classmethod
    def create_organization_group(cls, organization: Organization) -> str:
        """Get or create the organization group and return its id."""
        return cls._get_or_create_group(cls.get_organization_path(organization))["id"]

    @classmethod
    def add_user_to_organization_group(
        cls, keycloak_account: KeycloakAccount, organization: Organization
    ) -> None:
        cls._add_user_to_group(
            keycloak_account, cls.get_organization_path(organization)
        )

    @classmethod
    def add_users_to_organization_group(
        cls, keycloak_accounts: Iterable[KeycloakAccount], organization: Organization
    ) -> None:
        cls._add_users_to_group(
            keycloak_accounts, cls.get_organization_path(organization)
        )

    @classmethod
    def remove_user_from_organization_group(
        cls, keycloak_account: KeycloakAccount, organization: Organization
    ) -> None:
        cls._remove_user_from_group(
            keycloak_account, cls.get_organization_path(organization)
        )

    @classmethod
    def get_people_group_path(cls, people_group: PeopleGroup) -> str | None:
        if not people_group.keycloak_code or not people_group.organization:
            return None
        organization_path = cls.get_organization_path(people_group.organization)
        return f"{organization_path}/{people_group.keycloak_code}"

    @classmethod
    def get_people_group_group(cls, people_group: PeopleGroup) -> dict | None:
        path = cls.get_people_group_path(people_group)
        return cls._get_group(path) if path else None

    @classmethod
    def get_or_create_people_group_group(cls, people_group: PeopleGroup) -> dict | None:
        path = cls.get_people_group_path(people_group)
        return cls._get_or_create_group(path) if path else None

    @classmethod
    def add_user_to_people_group_group(
        cls, keycloak_account: KeycloakAccount, people_group: PeopleGroup
    ) -> None:
        path = cls.get_people_group_path(people_group)
        if path:
            cls._add_user_to_group(keycloak_account, path)

    @classmethod
    def add_users_to_people_group_group(
        cls, keycloak_accounts: Iterable[KeycloakAccount], people_group: PeopleGroup
    ) -> None:
        path = cls.get_people_group_path(people_group)
        if path:
            cls._add_users_to_group(keycloak_accounts, path)

    @classmethod
    def remove_user_from_people_group_group(
        cls, keycloak_account: KeycloakAccount, people_group: PeopleGroup
    ) -> None:
        path = cls.get_people_group_path(people_group)
        if path:
            cls._remove_user_from_group(keycloak_account, path)

    @staticmethod
    def parse_organization_group_path(
        path: str,
    ) -> tuple[str | None, str | None]:
        """
        Parse a keycloak group path under /organizations.

        - /organizations/{org_code} -> (org_code, None)
        - /organizations/{org_code}/{group_code} -> (org_code, group_code)
        - anything else (including deeper paths) -> (None, None)
        """
        segments = path.strip("/").split("/") if path else []
        if not segments or segments[0] != "organizations":
            return None, None
        if len(segments) == 2 and segments[1]:
            return segments[1], None
        if len(segments) == 3 and segments[1] and segments[2]:
            return segments[1], segments[2]
        return None, None

    @classmethod
    def sanitize_group_keycloak(
        cls, keycloak_account: KeycloakAccount
    ) -> KeycloakGroupInfo:

        organization_codes = []
        people_groups_filter = models.Q(pk__in=[])
        is_admin = False
        with suppress(KeycloakGetError):
            keycloak_groups = cls.get_user_groups(keycloak_account)
            for group in keycloak_groups:
                path = group.get("path", "")
                if path == "/projects/administrators":
                    is_admin = True
                    continue
                organization_code, people_group_code = (
                    cls.parse_organization_group_path(path)
                )
                if organization_code and people_group_code:
                    people_groups_filter |= models.Q(
                        organization__code=organization_code,
                        keycloak_code=people_group_code,
                    )
                elif organization_code:
                    organization_codes.append(organization_code)
        return KeycloakGroupInfo(
            is_administrator=is_admin,
            organizations=Organization.objects.filter(code__in=organization_codes),
            people_groups=PeopleGroup.objects.filter(people_groups_filter),
        )

    @classmethod
    def get_missing_organizations_keycloak(
        cls, keycloak_account: KeycloakAccount, keycloak_groups_infos: KeycloakGroupInfo
    ) -> models.QuerySet[Organization]:
        """get organizations set in keycloak but not in projects"""

        return keycloak_groups_infos.organizations.exclude(
            pk__in=Organization.objects.filter(
                groups__users__keycloak_account=keycloak_account
            )
        ).distinct()

    @classmethod
    def get_missing_people_groups_keycloak(
        cls, keycloak_account: KeycloakAccount, keycloak_groups_infos: KeycloakGroupInfo
    ) -> models.QuerySet[PeopleGroup]:
        """
        Get people groups set in keycloak but not in projects, for which the user
        has a role in the people group's organization.
        """
        user = keycloak_account.user
        return (
            keycloak_groups_infos.people_groups.filter(
                organization__groups__data__content_type=(
                    ContentType.objects.get_for_model(Organization)
                ),
                organization__groups__users=user,
            )
            .exclude(
                pk__in=PeopleGroup.objects.filter(
                    groups__data__content_type=ContentType.objects.get_for_model(
                        PeopleGroup
                    ),
                    groups__users=user,
                )
            )
            .distinct()
        )

    @classmethod
    @transaction.atomic
    def import_user(cls, keycloak_id: str) -> ProjectUser:
        """Create a user in Projects from its keycloak account."""
        try:
            keycloak_user = cls.get_user(keycloak_id)
        except KeycloakGetError as err:
            raise RemoteKeycloakAccountNotFound from err
        user = ProjectUser.objects.create(
            email=keycloak_user.get("username", ""),
            given_name=keycloak_user.get("firstName", ""),
            family_name=keycloak_user.get("lastName", ""),
        )
        keycloak_account = KeycloakAccount.objects.create(
            keycloak_id=keycloak_id,
            username=keycloak_user.get("username", ""),
            email=keycloak_user.get("email", ""),
            user=user,
        )
        cls.set_user_projects_groups(keycloak_account)
        user.groups.add(get_default_group())
        return user

    @classmethod
    def sync_user_projects_groups(cls, user: ProjectUser) -> ProjectUser:
        """Add the organizations and people groups set in keycloak to the user."""
        with suppress(KeycloakGetError):
            return cls.set_user_projects_groups(user.keycloak_account).user
        return user

    @classmethod
    def set_user_projects_groups(
        cls, keycloak_account: KeycloakAccount
    ) -> KeycloakAccount:

        keycloak_groups_infos = cls.sanitize_group_keycloak(keycloak_account)

        # Handle superadmin group
        if keycloak_groups_infos.is_administrator:
            keycloak_account.user.groups.add(get_superadmins_group())

        # Add missing groups
        for organization in cls.get_missing_organizations_keycloak(
            keycloak_account, keycloak_groups_infos
        ):
            keycloak_account.user.groups.add(organization.get_users())

        # Add missing people groups as member, only if the user has a role in
        # their organization (organizations are added first, so it can also come
        # from keycloak). Existing people group roles are kept.
        for people_group in cls.get_missing_people_groups_keycloak(
            keycloak_account, keycloak_groups_infos
        ):
            keycloak_account.user.groups.add(people_group.get_members())
            people_group.set_role_groups_members()
            people_group.save()  # Trigger reindexing

        return keycloak_account

    @classmethod
    def _update_user(cls, keycloak_id: str, payload: dict):
        return cls.service().update_user(user_id=keycloak_id, payload=payload)

    @classmethod
    def update_user(cls, keycloak_account: KeycloakAccount):
        keycloak_user = cls.get_user(keycloak_account.keycloak_id)
        user = keycloak_account.user
        if hasattr(user, "google_account") or (
            keycloak_account.email
            and keycloak_account.username != keycloak_account.email
        ):
            username = user.email
            email = user.personal_email
        else:
            username = user.email
            email = user.email
        keycloak_account.username = username
        keycloak_account.email = email
        keycloak_account.save()
        payload = {
            "username": username,
            "email": email,
            "firstName": keycloak_account.user.given_name,
            "lastName": keycloak_account.user.family_name,
            "attributes": {
                **keycloak_user.get("attributes", {}),
                "locale": [keycloak_account.user.language],
            },
        }
        return cls._update_user(
            keycloak_id=keycloak_account.keycloak_id, payload=payload
        )

    @classmethod
    def delete_user(cls, keycloak_account: KeycloakAccount):
        keycloak_admin = cls.service()
        try:
            keycloak_admin.get_user(keycloak_account.keycloak_id)
            keycloak_admin.delete_user(user_id=keycloak_account.keycloak_id)
        except KeycloakGetError:
            logger.info(
                f"Deleted user {keycloak_account.keycloak_id} does not exist in Keycloak"  # noqa: E713
            )

    @classmethod
    def get_client_id(cls, client_name: str):
        return cls.service().get_client_id(client_name)

    @classmethod
    def get_client(cls, client_id: str):
        return cls.service().get_client(client_id)

    @classmethod
    def update_client(cls, client_id: str, payload: dict[str, str | bool]):
        return cls.service().update_client(client_id, payload)
