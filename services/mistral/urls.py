from rest_framework.routers import DefaultRouter

from apps.commons.urls import organization_router_register

from .views import (
    RecommendationsViewSet,
)

mistral_router = DefaultRouter()

organization_router_register(
    mistral_router,
    r"recommendations",
    RecommendationsViewSet,
    basename="Recommendations",
)
