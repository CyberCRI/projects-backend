from django.apps import AppConfig


class KeycloakConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "services.keycloak"

    def ready(self):
        import services.keycloak.signals  # noqa: F401
