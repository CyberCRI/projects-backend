from functools import cached_property

from django.http import QueryDict
from rest_framework import serializers

from apps.modules.base import DEFAULT_QUERY_MODULES_KEYS, AbstractModules


class ModulesSerializers(serializers.ModelSerializer):
    """Modules serializers to return how many elements is linked to objects"""

    modules = serializers.SerializerMethodField()

    @cached_property
    def __modules_keys(self):
        request = self.context.get("request")
        query = request.query_params if request else QueryDict()

        modules_keys = None
        related_module: AbstractModules = self.Meta.model.get_related_module()
        # if modules is set queryparams , return list elements (for multiples modules)
        # get from priority
        if related_module.module_key_name in query:
            print("related_module.module_key_name in", related_module.module_key_name)
            modules_keys = query.getlist(related_module.module_key_name)
        elif DEFAULT_QUERY_MODULES_KEYS in query:
            print("DEFAULT_QUERY_MODULES_KEYS in", DEFAULT_QUERY_MODULES_KEYS)

            modules_keys = query.getlist(DEFAULT_QUERY_MODULES_KEYS)

        print(modules_keys)

        # if modules is not set, get "default" values from Meta serializer
        if modules_keys is None:
            modules_keys = getattr(self.Meta, "modules_keys", None)

        if modules_keys is not None and "all" in modules_keys:
            modules_keys = self.Meta.model.get_related_module().modules_keys()

        print("result for ", modules_keys)
        return tuple(modules_keys) if modules_keys is not None else None

    def get_modules(self, instance):
        request = self.context.get("request")
        organization = self.context.get("organization")

        return instance.modules_by_user(request.user, organization=organization).count(
            self.__modules_keys
        )
