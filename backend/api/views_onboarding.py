"""متابعة الإعداد الأول (وثيقة التصميم 9، الصف 0b): الخطوات 5–10 بعد إنشاء المتجر والمالك.

الخطوات 1–4 (نوع التشغيل، المتجر، المالك، عبارة الاسترداد) إلزامية قبل أي دخول. ما بعدها
يحتاج جلسة مالك (الترخيص مثلاً)، فيُعرض متابعةً يمكن إتمامها أو تخطيها، وحالتها في الإعدادات.
لا تُنشئ هذه الخطوات أي بيانات تجريبية.
"""

from rest_framework.response import Response
from rest_framework.views import APIView

from backend.core import store_settings

from . import permissions as P

STEPS = ("license", "import", "devices", "staff", "backup", "trial")
STATES = ("done", "skipped", "todo")


def state() -> dict:
    saved = store_settings.load().get("onboarding") or {}
    steps = {s: saved.get(s, "todo") if saved.get(s) in STATES else "todo" for s in STEPS}
    return {"steps": steps, "remaining": sum(1 for v in steps.values() if v == "todo")}


class OnboardingView(APIView):
    permission_classes = [P.roles(P.SUPERVISOR, safe_allowed=P.READ_ALL)]

    def get(self, request):
        return Response(state())

    def put(self, request):
        step = request.data.get("step")
        value = request.data.get("state")
        if step not in STEPS or value not in STATES:
            return Response({"error": "invalid", "detail": "خطوة أو حالة غير معروفة"}, status=422)
        saved = dict(store_settings.load().get("onboarding") or {})
        saved[step] = value
        store_settings.update(onboarding=saved)
        return Response(state())
