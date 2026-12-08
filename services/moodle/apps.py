from django.apps import AppConfig


class MoodleConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "services.moodle"

    def ready(self):
        import services.moodle.signals  # noqa: F401
