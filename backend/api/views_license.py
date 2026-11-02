"""الترخيص: الحالة للجميع، والتثبيت للمالك. لا شيء هنا يوقف البيع."""

from rest_framework.response import Response
from rest_framework.views import APIView

from backend.licensing import license as L

from . import permissions as P
from .audit import record


class LicenseView(APIView):
    permission_classes = [P.roles(P.OWNER, safe_allowed=P.READ_ALL)]

    def get(self, request):
        return Response(L.current().as_dict())

    def post(self, request):
        text = request.data.get("content")
        if not isinstance(text, str) or not text.strip():
            return Response({"error": "invalid", "detail": "ملف الترخيص فارغ"}, status=422)
        try:
            status = L.install(text.encode("utf-8"))
        except L.LicenseError as exc:
            return Response({"error": "invalid_license", "detail": str(exc)}, status=422)
        record(
            request.user,
            "license.install",
            "license",
            None,
            {"license_id": status.payload.get("license_id"), "state": status.state},
        )
        return Response(status.as_dict(), status=201)
