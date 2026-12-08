from django import forms
from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest

from .interface import MoodleService
from .models import MoodleCohort, MoodleCourse, MoodleIntegration


class MoodleIntegrationForm(forms.ModelForm):
    """The token is write only: it is never displayed, and left unchanged if the
    field is empty."""

    token = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
        help_text="Moodle web services token. Leave empty to keep the current one.",
    )

    class Meta:
        model = MoodleIntegration
        fields = "__all__"

    def clean_token(self):
        token = self.cleaned_data.get("token")
        if token:
            return token
        if self.instance.pk:
            return self.instance.token
        raise forms.ValidationError("A token is required.")


@admin.register(MoodleIntegration)
class MoodleIntegrationAdmin(admin.ModelAdmin):
    form = MoodleIntegrationForm
    list_display = ("name", "base_url", "auth_method", "enabled")
    list_filter = ("enabled", "organizations")
    search_fields = ("name", "base_url")
    filter_horizontal = ("organizations",)
    actions = ["test_connection"]

    @admin.action(description="Test connection")
    def test_connection(self, request: HttpRequest, queryset: QuerySet):
        for integration in queryset:
            try:
                info = MoodleService(integration).get_site_info()
                self.message_user(
                    request,
                    f"{integration}: connected to {info.get('sitename')} as "
                    f"{info.get('username')}",
                    messages.SUCCESS,
                )
            except Exception as e:  # noqa: BLE001
                self.message_user(
                    request,
                    f"{integration}: {e.__class__.__name__}: {e}",
                    messages.ERROR,
                )


@admin.register(MoodleCohort)
class MoodleCohortAdmin(admin.ModelAdmin):
    list_display = ("name", "moodle_id", "integration")
    list_filter = ("integration",)
    search_fields = ("name", "moodle_id")
    filter_horizontal = ("people_groups",)


@admin.register(MoodleCourse)
class MoodleCourseAdmin(admin.ModelAdmin):
    list_display = ("name", "moodle_id", "role_id", "integration")
    list_filter = ("integration",)
    search_fields = ("name", "moodle_id")
    filter_horizontal = ("people_groups",)
