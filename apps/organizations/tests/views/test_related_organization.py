from unittest import TestCase

from django.apps import apps

from apps.commons.mixins import OrganizationRelated


class TestOrganizationRelatedMixins(TestCase):
    def test_organization_related_mixins(self):
        errors = []
        for app, models in apps.all_models.items():
            for name, model in models.items():
                if not issubclass(model, OrganizationRelated):
                    continue

                if (
                    model.get_related_organizations
                    is not OrganizationRelated.get_related_organizations
                ):
                    continue
                errors.append(f"{app}.{name}")

        if errors:
            raise AssertionError(
                f"Some models are not defined method `get_related_organizations`: {errors}"
            )
