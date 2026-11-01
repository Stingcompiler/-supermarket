from django.urls import path, re_path

from backend.core.views import HealthView, spa_asset, spa_index
from backend.printing.views import PrintersView, PrintTestView

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("api/printers/", PrintersView.as_view(), name="printers"),
    path("api/print-test/", PrintTestView.as_view(), name="print-test"),
    re_path(r"^assets/(?P<path>.+)$", spa_asset, name="spa-asset"),
    path("", spa_index, name="spa-index"),
]
