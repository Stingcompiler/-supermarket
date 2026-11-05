from django.conf import settings
from django.db import connection
from django.http import FileResponse, Http404
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.static import serve
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.platform import paths

from . import runtime
from .version import SCHEMA_VERSION, app_version


def _db_ok() -> bool:
    if runtime.switching() or runtime.restart_required():
        # الاتصال الآن ينشئ قاعدة فارغة في مكان المنحّاة (5-T1)، أو يفتح ما ليس القاعدة (5-V1)
        return False
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            return cur.fetchone() == (1,)
    except Exception:
        return False


class HealthView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(
            {
                "status": "ok" if runtime.accepting_writes() else "shutting_down",
                "app_version": app_version(),
                "schema_version": SCHEMA_VERSION,
                "run_id": runtime.RUN_ID,
                "db_ok": _db_ok(),
                "data_dir": str(paths.data_dir()),
            }
        )


# ---------- الواجهة المبنية (frontend/dist) ----------


@ensure_csrf_cookie
def spa_index(request):
    index = settings.FRONTEND_DIST / "index.html"
    if not index.is_file():
        raise Http404("الواجهة غير مبنية: شغّل npm run build داخل frontend/")
    response = FileResponse(open(index, "rb"), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return response


def spa_asset(request, path):
    return serve(request, path, document_root=settings.FRONTEND_DIST / "assets")
