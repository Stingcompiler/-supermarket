"""شاشة «التحديث»: الإصدار الحالي وسجل التحديثات ونسخ الأمان. التحديث نفسه يدوي بالمثبّت."""

from rest_framework.response import Response
from rest_framework.views import APIView

from backend.core import upgrade
from backend.core.version import SCHEMA_VERSION, app_version

from . import permissions as P


class UpdateInfoView(APIView):
    permission_classes = [P.roles(P.SUPERVISOR)]

    def get(self, request):
        return Response(
            {
                "app_version": app_version(),
                "schema_version": SCHEMA_VERSION,
                "history": upgrade.history(),
            }
        )
