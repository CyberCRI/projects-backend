from rest_framework import serializers


class SimilaritySerializers:
    """serializer for serializer a similarity models (with CosineDistance)"""

    def get_fields(self):
        fields = super().get_fields()

        fields["similarity"] = serializers.SerializerMethodField()

        return fields

    def get_similarity(self, instance):
        return getattr(instance, "similarity", None)

    def to_representation(self, instance):
        data = super().to_representation(instance)

        if not hasattr(instance, "similarity"):
            data.pop("similarity", None)

        return data
