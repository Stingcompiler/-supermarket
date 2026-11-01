from django.urls import include, path, re_path

from backend.core.views import HealthView, spa_asset, spa_index
from backend.printing.views import PrintersView, PrintTestView

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("api/printers/", PrintersView.as_view(), name="printers"),
    path("api/print-test/", PrintTestView.as_view(), name="print-test"),
    path("api/", include("backend.api.urls")),
    re_path(r"^assets/(?P<path>.+)$", spa_asset, name="spa-asset"),
    path("", spa_index, name="spa-index"),
    # مسارات الواجهة (react-router) تُخدم بنفس index.html
    re_path(r"^(?!api/|assets/|health/).+$", spa_index, name="spa-routes"),
]
