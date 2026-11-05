"""حراسة الخادم المحلي.

1. BootSecretMiddleware: كل طلب يحتاج كوكي جلسة هذا التشغيل؛ تُمنح الجلسة مرة
   بتقديم ?boot=<secret> الذي ولّده launcher. /health/ مستثنى (يستطلعه launcher).
   إن لم يُضبط سر (لا launcher) يُرفض كل شيء ما لم يُفعَّل RAF_DEV_ALLOW_NO_BOOT.
2. WriteGateMiddleware: بعد بدء الإغلاق تُرفض كل طلبات الكتابة بـ503.
"""

import hmac
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse

from . import runtime

SESSION_KEY = "raf_run"
EXEMPT_PATHS = ("/health/",)
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


class BootSecretMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path in EXEMPT_PATHS:
            return self.get_response(request)

        secret = runtime.boot_secret()
        if secret is None:
            if getattr(settings, "RAF_DEV_ALLOW_NO_BOOT", False):
                return self.get_response(request)
            return _forbidden()

        offered = request.GET.get("boot")
        if offered is not None:
            if hmac.compare_digest(offered.encode(), secret.encode()):
                request.session.cycle_key()
                request.session[SESSION_KEY] = runtime.RUN_ID
                rest = request.GET.copy()
                del rest["boot"]
                query = urlencode(list(rest.lists()), doseq=True)
                return HttpResponseRedirect(request.path + (f"?{query}" if query else ""))
            return _forbidden()

        if request.session.get(SESSION_KEY) == runtime.RUN_ID:
            return self.get_response(request)
        return _forbidden()


class WriteGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if runtime.switching() and not request.path.startswith("/health"):
            # تبديل القاعدة جارٍ: أي طلب يفتح اتصالاً ينشئ قاعدة فارغة في مكان المنحّاة (5-T1)
            return JsonResponse(
                {
                    "error": "restore_in_progress",
                    "detail": "الاستعادة جارية؛ أعد المحاولة بعد لحظات.",
                },
                status=503,
            )
        if request.method not in SAFE_METHODS and not runtime.accepting_writes():
            return JsonResponse(
                {"error": "shutting_down", "detail": "التطبيق قيد الإغلاق؛ لم يُنفَّذ الطلب."},
                status=503,
            )
        return self.get_response(request)


def _forbidden():
    return JsonResponse({"error": "forbidden", "detail": "جلسة محلية غير صالحة."}, status=403)


READER_WRITE_ALLOWLIST = ("/api/auth/login/", "/api/auth/logout/", "/api/reader/exit/")


class ReaderModeMiddleware:
    """وضع المدير: كل طلب غير قراءة يُرفض 403 على مستوى الخادم (عدا الدخول والخروج)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            runtime.mode() == runtime.READER
            and request.method not in SAFE_METHODS
            and request.path not in READER_WRITE_ALLOWLIST
        ):
            return JsonResponse(
                {"error": "read_only", "detail": "وضع التقارير — قراءة فقط. لا تُسجَّل أي عملية."},
                status=403,
            )
        return self.get_response(request)


class ApiCsrfMiddleware:
    """CSRF مفروض على كل طلب كتابة تحت /api/ حتى لو كان العرض معفى (DRF يعفي APIView)."""

    def __init__(self, get_response):
        from django.middleware.csrf import CsrfViewMiddleware

        self.get_response = get_response
        self._csrf = CsrfViewMiddleware(get_response)

    def __call__(self, request):
        if request.path.startswith("/api/") and request.method not in SAFE_METHODS:
            self._csrf.process_request(request)
            rejection = self._csrf.process_view(request, None, (), {})
            if rejection is not None:
                return JsonResponse(
                    {"error": "csrf", "detail": "رمز الحماية مفقود؛ أعد تحميل الصفحة."}, status=403
                )
        return self.get_response(request)
