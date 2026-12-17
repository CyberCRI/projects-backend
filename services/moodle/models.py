from django.db import models

from apps.commons.encryption import EncryptedTextField
from apps.commons.mixins import TimestampedModelMixin

from .enums import MoodleRole


class MoodleIntegration(TimestampedModelMixin):
    """
    A Moodle instance, reached through its web services REST API.

    Attributes:
    ----------
        name: CharField
            Display name of the integration.
        base_url: URLField
            Root URL of the Moodle instance, e.g. https://moodle.example.com
        token: EncryptedTextField
            Web services token, encrypted in database. Never displayed.
        auth_method: CharField
            Moodle auth plugin of the users created by Projects. It must match how
            users log into Moodle so their account is linked on first login
            (oauth2 for Keycloak through Moodle OAuth 2 services).
        organization: ForeignKey
            Optional organization this integration belongs to.
        enabled: BooleanField
            Disabled integrations are not synced.
    """

    name = models.CharField(max_length=255)
    base_url = models.URLField()
    token = EncryptedTextField()
    auth_method = models.CharField(max_length=50, default="oauth2")
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="moodle_integrations",
    )
    enabled = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return (
            f"<MoodleIntegration pk={self.pk} {self.name!r} base_url={self.base_url!r}>"
        )


class MoodleCohort(models.Model):
    """
    A Moodle cohort. Members of the linked people groups are added to it.

    Attributes:
    ----------
        integration: ForeignKey
            Moodle instance of the cohort.
        moodle_id: PositiveIntegerField
            Id of the cohort in Moodle.
        name: CharField
            Display name of the cohort.
        people_groups: ManyToManyField
            People groups whose members are added to the cohort.
    """

    integration = models.ForeignKey(
        MoodleIntegration, on_delete=models.CASCADE, related_name="cohorts"
    )
    moodle_id = models.PositiveIntegerField()
    name = models.CharField(max_length=255, blank=True, null=True)
    people_groups = models.ManyToManyField(
        "accounts.PeopleGroup", related_name="moodle_cohorts", blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "moodle_id"],
                name="unique_moodle_cohort_per_integration",
            )
        ]

    def __str__(self) -> str:
        return f"{self.integration} - {self.name or self.moodle_id}"

    def __repr__(self) -> str:
        return f"<MoodleCohort pk={self.pk} {self.name!r}>"


class MoodleCourse(models.Model):
    """
    A Moodle course. Members of the linked people groups are enrolled in it.

    Attributes:
    ----------
        integration: ForeignKey
            Moodle instance of the course.
        moodle_id: PositiveIntegerField
            Id of the course in Moodle.
        name: CharField
            Display name of the course.
        role_id: PositiveIntegerField
            Moodle role given when enrolling users (student by default). Not
            restricted to MoodleRole: a Moodle site can have custom roles.
        people_groups: ManyToManyField
            People groups whose members are enrolled in the course.
    """

    integration = models.ForeignKey(
        MoodleIntegration, on_delete=models.CASCADE, related_name="courses"
    )
    moodle_id = models.PositiveIntegerField()
    name = models.CharField(max_length=255, blank=True, null=True)
    role_id = models.PositiveIntegerField(default=MoodleRole.STUDENT)
    people_groups = models.ManyToManyField(
        "accounts.PeopleGroup", related_name="moodle_courses", blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "moodle_id"],
                name="unique_moodle_course_per_integration",
            )
        ]

    def __str__(self) -> str:
        return f"{self.integration} - {self.name or self.moodle_id}"

    def __repr__(self) -> str:
        return f"<MoodleCourse pk={self.pk} {self.name!r}>"
