import logging
from collections.abc import Collection
from functools import cache
from typing import Any, Iterable, Optional

from django.contrib.auth.models import Group
from django.db.models import Model, Q
from django.utils.translation import gettext_lazy as _
from rest_framework import mixins, serializers, viewsets
from rest_framework.settings import import_from_string

from apps.accounts.models import PrivacySettings, ProjectUser
from apps.commons.mixins import HasOwner
from apps.commons.models import GroupData
from apps.commons.utils import process_text, remove_images_text
from apps.files.models import Image
from apps.organizations.models import Organization
from apps.projects.models import Project

logger = logging.getLogger(__name__)


class ProjectRelatedSerializer(serializers.ModelSerializer):
    """Base serializer for serializers related to projects."""

    def get_related_project(self) -> Project | None:
        """Retrieve the related projects"""
        raise NotImplementedError()


class OrganizationRelatedSerializer(serializers.ModelSerializer):
    """Base serializer for serializers related to organizations."""

    def get_related_organizations(self) -> list[Organization]:
        """Retrieve the related organizations"""
        raise NotImplementedError()


class EmailAddressSerializer(serializers.Serializer):
    email = serializers.EmailField()


class FilteredListSerializer(serializers.ListSerializer):
    """`ListSerializer` which accepts a list of Q objects to filter the data."""

    def __init__(self, *args, filters: Collection[Q] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.filters = filters

    def to_representation(self, data):
        data = data.all()
        if self.filters:
            data = data.filter(*self.filters)
        return super().to_representation(data)


class LazySerializer(serializers.Serializer):
    """Allows to define a lazy serializer.
    This can be useful to circumvent circular imports.
    Take a dotted reference to a serializer, any remaining `args` and `kwargs`
    are passed down to the serializer.
    """

    def __init__(self, ref, *args, **kwargs):
        self._args = args
        self._kwargs = kwargs
        self._reference_as_string = ref
        self._reference_as_serializer = None

    def __getattr__(self, item):
        return getattr(self._reference_as_serializer, item)

    def __getattribute__(self, attr):
        attrs = [
            "_args",
            "_kwargs",
            "_reference_as_string",
            "_reference_as_serializer",
            "_creation_counter",
        ]
        # _creation_counter is called when initializing the serializer which uses this LazyRefSerializer field
        if attr not in attrs and self._reference_as_serializer is None:
            referenced_serializer = import_from_string(self._reference_as_string, "")
            self._reference_as_serializer = referenced_serializer(
                *self._args, **self._kwargs
            )
            self.__class__ = referenced_serializer
            self.__dict__.update(self._reference_as_serializer.__dict__)
        return object.__getattribute__(self, attr)


class RetrieveUpdateModelViewSet(
    mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet
):
    """
    A viewset that provides `retrieve`, `list`, `update` and `partial_update`
    actions.

    To use it, override the class and set the `.queryset` and
    `.serializer_class` attributes.
    """


class ReadUpdateModelViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    A viewset that provides `retrieve`, `list`, `update` and `partial_update`
    actions.

    To use it, override the class and set the `.queryset` and
    `.serializer_class` attributes.
    """


class CreateListModelViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet
):
    """
    A viewset that provides `list` and `create` actions.

    To use it, override the class and set the `.queryset` and
    `.serializer_class` attributes.
    """


class StringsImagesSerializer(serializers.ModelSerializer):
    """
    A base serializer that safely processes base64 images in text fields.
    It replaces base64 images with uploaded image references during serialization.
    """

    string_images_fields: list[str] = []
    string_images_forbid_fields: list[str] = []
    string_images_upload_to: str = ""
    string_images_view: str = ""
    string_images_process_template: bool = False
    string_images_field_name: str = "images"

    def get_string_images_kwargs(
        self, instance: Model, field_name: str, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Get additional kwargs for image processing based on the instance."""
        return {}

    def get_string_images_owner(
        self, instance: Model, field_name: str, *args: Any, **kwargs: Any
    ) -> ProjectUser | None:
        """Get the owner for image processing based on the instance."""
        request = self.context.get("request")
        return request.user if request else None

    def add_string_images_to_instance(
        self, instance: Model, images: list["Image"]
    ) -> None:
        """Add images to the instance's images field."""
        if self.instance and images:
            field = getattr(self.instance, self.string_images_field_name, None)
            if field:
                field.add(*images)
        return instance

    def save(self, **kwargs):
        create = not self.instance
        updated = False
        images = []
        if create:
            super().save(**kwargs)
        for field in self.string_images_fields:
            if field in self.validated_data:
                content = self.validated_data[field]
                owner = self.get_string_images_owner(self.instance, field)
                image_kwargs = self.get_string_images_kwargs(self.instance, field)
                updated_content, images_to_add = process_text(
                    text=content,
                    instance=self.instance,
                    upload_to=self.string_images_upload_to,
                    view=self.string_images_view,
                    owner=owner,
                    process_template=self.string_images_process_template,
                    **image_kwargs,
                )
                if updated_content != content:
                    updated = True
                self.validated_data[field] = updated_content
                images.extend(images_to_add)
        for field in self.string_images_forbid_fields:
            if field in self.validated_data:
                content = self.validated_data[field]
                new_content = remove_images_text(content)
                if new_content != content:
                    updated = True
                self.validated_data[field] = new_content

        if create and not images and not updated:
            return self.instance
        instance = super().save(**kwargs)
        return self.add_string_images_to_instance(instance, images)


class BaseLocationSerializer(
    StringsImagesSerializer,
    serializers.ModelSerializer,
):
    string_images_forbid_fields: list[str] = ["title", "description"]

    class Meta:
        fields = ["id", "title", "description", "lat", "lng", "type"]

    def _check_gis(self, value):
        """check gps coord num"""
        if -90 <= value <= 90:
            raise serializers.ValidationError(
                _("The value must be between -90 and 90.")
            )
        return value

    def valiate_lat(self, value):
        return self._check_gis(super().validate_lat(value))

    def valiate_lng(self, value):
        return self._check_gis(super().validate_lng(value))


class PrivacySerializer:
    instance: ProjectUser

    def __init__(self, *ar, **kw):
        super().__init__(*ar, **kw)
        self._privacy_settings = cache(self._privacy_settings)

    def _get_user(self, instance):
        if isinstance(instance, ProjectUser):
            return instance
        if isinstance(instance, HasOwner):
            return instance.get_owner()

        logger.warning(
            "Invalid get user from privacySerializer: user=%r", type(instance)
        )
        return None

    def _privacy_settings(
        self, instance
    ) -> tuple[Optional[PrivacySettings], bool, bool]:

        instance = self._get_user(instance)

        if instance is None:
            return None, False, False
        try:
            settings = instance.privacy_settings
        except ProjectUser.privacy_settings.RelatedObjectDoesNotExist:
            # if user are not privacy_settings set, create a empty one (whitout save)
            settings = PrivacySettings(user=instance)

        request = self.context.get("request")

        if request is None:
            logger.warning("Request is not set in serialier %r", type(self))
            return None, False, False

        user: ProjectUser = request.user

        if user.is_anonymous:
            is_in_org = is_org_admin = False
        elif user.pk == instance.pk or user.is_superuser:
            is_in_org = is_org_admin = True
        else:
            is_in_org = instance.groups.filter(
                organizations__isnull=False,
                organizations__in=request.user.get_organizations_queryset(),
            ).exists()

            is_org_admin = Group.objects.filter(
                Q(
                    organizations__isnull=False,
                    organizations__in=instance.get_organizations_queryset(),
                    users=request.user,
                )
                & (
                    Q(data__role=GroupData.Role.ADMINS)
                    | Q(data__role=GroupData.Role.FACILITATORS)
                )
            ).exists()

        return settings, is_in_org, is_org_admin

    def _field_is_private(self, instance, field: str) -> bool:
        """check if field from privacysettings is private from user"""

        privacy_settings, is_in_org, is_org_admin = self._privacy_settings(instance)

        # not privacy_settings, return all privayc field
        if privacy_settings is None:
            return True

        match getattr(privacy_settings, field):
            case PrivacySettings.PrivacyChoices.PUBLIC:
                return False
            case PrivacySettings.PrivacyChoices.ORGANIZATION:
                return not is_in_org
            case PrivacySettings.PrivacyChoices.HIDE:
                return not is_org_admin
        return True


class ExludeSerializerField:
    def __init__(self, *args, excludes_fields: Iterable[str] | None = None, **kwargs):
        super().__init__(*args, **kwargs)

        for field in excludes_fields or []:
            self.fields.pop(field, None)
