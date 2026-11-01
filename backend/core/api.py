"""أساس واجهات API المحلية في المرحلة 1 (قبل مصادقة الموظفين في المرحلة 2).

الحماية: جلسة التشغيل (BootSecretMiddleware) + CSRF مفروض على كل طلب كتابة.
"""

from rest_framework.authentication import CSRFCheck
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class LocalAPIView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in SAFE_METHODS:
            check = CSRFCheck(lambda _req: None)
            check.process_request(request)
            reason = check.process_view(request, None, (), {})
            if reason:
                raise PermissionDenied(f"CSRF: {reason}")
