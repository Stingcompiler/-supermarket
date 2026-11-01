from django.urls import path, re_path

from backend.core.views import HealthView, spa_asset, spa_index

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    re_path(r"^assets/(?P<path>.+)$", spa_asset, name="spa-asset"),
    path("", spa_index, name="spa-index"),
]
