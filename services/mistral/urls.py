from rest_framework.routers import DefaultRouter

from apps.commons.urls import organization_router_register

from .views import (
    ProjectRecommendationsViewset,
    RecommendationsViewSetV2,
    UserRecommendationsViewset,
)

mistral_router = DefaultRouter()


organization_router_register(
    mistral_router,
    r"recommended-project",
    ProjectRecommendationsViewset,
    basename="RecommendedProjects",
)
organization_router_register(
    mistral_router,
    r"recommended-user",
    UserRecommendationsViewset,
    basename="RecommendedUsers",
)


organization_router_register(
    mistral_router,
    r"recomendations",
    RecommendationsViewSetV2,
    basename="reco",
)
