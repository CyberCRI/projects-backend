from django.db.models import IntegerChoices


class MoodleRole(IntegerChoices):
    """
    Ids of the roles created by a standard Moodle install. A Moodle site can
    rename them or add custom roles with other ids.
    """

    MANAGER = 1
    COURSE_CREATOR = 2
    EDITING_TEACHER = 3
    TEACHER = 4  # non-editing teacher
    STUDENT = 5
    GUEST = 6
    USER = 7  # authenticated user
    FRONTPAGE = 8  # authenticated user on the front page
