from django.db.models import Model
from rest_framework import permissions
from rest_framework.generics import get_object_or_404
from rest_framework.request import Request
from rest_framework.viewsets import GenericViewSet

from apps.accounts.models import PrivacySettings, ProjectUser
from apps.commons.mixins import OrganizationRelated, ProjectRelated
from apps.commons.permissions import IgnoreCall
from apps.commons.serializers import (
    OrganizationRelatedSerializer,
    ProjectRelatedSerializer,
)
from apps.files.models import Image
from apps.projects.models import Project

from .models import Organization


class OrganizationRelatedPermission(IgnoreCall):
    def get_related_organizations(
        self, request: Request, view: GenericViewSet, obj: Model = None
    ) -> list[Organization]:
        # Une seule évaluation du queryset de la vue (réutilisé pour `.model`
        # et le fallback final) — au lieu d'appeler `get_queryset()` à chaque fois.
        viewset_qs = view.get_queryset()
        model = viewset_qs.model

        # Lookup calculé une seule fois au lieu de 4 fois dans la méthode.
        lookup_kwarg = view.lookup_url_kwarg or view.lookup_field
        lookup_value = (
            view.kwargs.get(lookup_kwarg) or view.kwargs.get(view.lookup_field)
            if lookup_kwarg
            else None
        )

        if model == Organization and lookup_value is not None:
            return Organization.objects.filter(code=lookup_value)

        if model == Project and lookup_value is not None:
            # `only("pk")` : on ne charge que la PK, `get_related_organizations()`
            # n'a besoin que de parcourir les relations. (Vérifier que la méthode
            # n'accède à aucun autre champ ; sinon retirer `.only(...)`.)
            project = get_object_or_404(Project.objects.only("pk"), pk=lookup_value)
            return project.get_related_organizations()

        if model in [ProjectUser, PrivacySettings] and lookup_value is not None:
            obj = get_object_or_404(ProjectUser.objects.only("pk"), id=lookup_value)

        # Test de dictionnaire (O(1), gratuit) avant la comparaison `model` —
        # et on évite le double accès à kwargs.
        if obj is None and model == Image and "user_id" in view.kwargs:
            obj = get_object_or_404(
                ProjectUser.objects.only("pk"), id=view.kwargs["user_id"]
            )

        if obj is None and "organization_code" in view.kwargs:
            return Organization.objects.filter(code=view.kwargs["organization_code"])

        if obj is None and "project_id" in view.kwargs:
            # `.first()` = 1 requête, au lieu de `exists()` + `get()` (2 requêtes).
            # Comportement identique : `None` si introuvable, les branches suivantes s'enchaînent.
            obj = (
                Project.objects.filter(pk=view.kwargs["project_id"]).only("pk").first()
            )

        if obj is None and "category_id" in view.kwargs:
            return Organization.objects.filter(
                project_categories__id=view.kwargs["category_id"]
            )

        if obj is None and lookup_value is not None:
            filter_kwargs = {view.lookup_field: lookup_value}
            obj = get_object_or_404(viewset_qs, **filter_kwargs)

        if obj is None and "organization" in view.request.data:
            return Organization.objects.filter(code=view.request.data["organization"])

        if obj is not None and isinstance(obj, OrganizationRelated):
            return obj.get_related_organizations()
        if obj is not None and isinstance(obj, ProjectRelated):
            project = obj.get_related_project()
            # `get_related_project()` peut renvoyer None → éviter l'AttributeError
            # qui partait en 500 au lieu de passer la suite.
            return project.get_related_organizations() if project else []

        serializer_class = view.get_serializer_class()
        if not issubclass(
            serializer_class, (OrganizationRelatedSerializer, ProjectRelatedSerializer)
        ):
            return []

        # Instanciation mutualisée : une seule branche d'init au lieu de deux blocs dupliqués.
        serializer = serializer_class(
            data=request.data, context=view.get_serializer_context()
        )
        serializer.is_valid()  # best effort — comportement d'origine conservé
        if isinstance(serializer, OrganizationRelatedSerializer):
            return serializer.get_related_organizations()
        return serializer.get_related_project().get_related_organizations()


def HasOrganizationPermission(  # noqa: N802
    codename: str, app: str = "organizations"
) -> permissions.BasePermission:
    class _HasOrganizationPermission(
        OrganizationRelatedPermission, permissions.BasePermission
    ):
        def _user_has_org_perm(self, request: Request, organizations) -> bool:
            """Logique commune aux deux méthodes `has_*_permission`."""
            user = request.user
            if not user.is_authenticated:
                return False
            # Nom de permission calculé une fois, hors de la boucle.
            perm = f"{app}.{codename}" if app else codename
            # `any()` short-circuite dès la première org autorisée :
            # on ne paie pas les requêtes guardian des orgs suivantes.
            return any(
                user.has_perm(perm, organization) for organization in organizations
            )

        def has_permission(self, request: Request, view: GenericViewSet) -> bool:
            return self._user_has_org_perm(
                request, self.get_related_organizations(request, view)
            )

        def has_object_permission(
            self, request: Request, view: GenericViewSet, obj: Model
        ) -> bool:
            return self._user_has_org_perm(
                request, self.get_related_organizations(request, view, obj)
            )

    return _HasOrganizationPermission
