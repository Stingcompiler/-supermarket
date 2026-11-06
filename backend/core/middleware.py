"""حراسة الخادم المحلي.

1. BootSecretMiddleware: كل طلب يحتاج كوكي جلسة هذا التشغيل؛ تُمنح الجلسة مرة
   بتقديم ?boot=<secret> الذي ولّده launcher. /health/ مستثنى (يستطلعه launcher).
   إن لم يُضبط سر (لا launcher) يُرفض كل شيء ما لم يُفعَّل RAF_DEV_ALLOW_NO_BOOT.
2. WriteGateMiddleware: بعد بدء الإغلاق تُرفض كل طلبات الكتابة بـ503.
"""

import hmac
import json
from urllib.parse import urlencode

from django.conf import settings
from django.db import connections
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
        # يُعدّ الطلب قبل أي فحص (5-X2): الاستعادة تغلق النافذة ثم تنتظر ما اجتاز البوابة قبلها،
        # فلا يفلت طلب فحصنا علمه ثم تأخر. القراءة تُعدّ أيضاً (5-X1): اتصالها أثناء النافذة يمسك
        # فهرس سجل القاعدة أو يحذفه حين يُغلق. و/health كغيره (5-Y2): يفحص التبديل ثم يفتح اتصالاً.
        write = request.method not in SAFE_METHODS
        (runtime.begin_write if write else runtime.begin_read)()
        try:
            return self._handle(request, write)
        finally:
            # اتصال الطلب يُغلق قبل انتهاء عدّه (5-Y2): Django يغلقه عند `request_finished` بعد
            # خروجنا، فكانت الاستعادة تظنه منتهياً وهو ما زال مفتوحاً على القاعدة
            _close_request_connections()
            (runtime.end_write if write else runtime.end_read)()

    def _handle(self, request, write: bool):
        if runtime.restart_required():
            # رجوع ناقص بعد استعادة فاشلة (5-U1): جزء من الحالة السابقة في المجلد الجانبي والعلامة
            # باقية؛ التشغيل التالي يستكمل الرجوع، ولا شيء قبله. يُفحص قبل `switching()` لأن التوقف
            # الحقيقي يبقي النافذة مغلقة (5-W3): الصفحة وملفاتها ومسارات الواجهة تُخدم (لا تمس
            # القاعدة) لتعرض الواجهة رسالة «أعد التشغيل» بعد إعادة تحميلها، و`/api/` يُرفض
            if request.path.startswith("/api/"):
                reason = runtime.restart_reason()
                if reason == runtime.RESTART_RESTORED:  # نجاح لا فشل (5-Z2)
                    detail = (
                        "اكتملت الاستعادة؛ أغلق التطبيق وأعد تشغيله لتبدأ العمل على البيانات "
                        "المستعادة."
                    )
                else:
                    detail = (
                        "تعذّر جزء من إعادة الحالة السابقة بعد استعادة فاشلة؛ "
                        "أغلق التطبيق وأعد تشغيله ليُستكمل آلياً."
                    )
                return JsonResponse(
                    {"error": "restart_required", "reason": reason, "detail": detail},
                    status=503,
                )
            return self.get_response(request)
        if runtime.switching() and not request.path.startswith("/health"):
            # تبديل القاعدة جارٍ: أي طلب يفتح اتصالاً ينشئ قاعدة فارغة في مكان المنحّاة (5-T1)
            return JsonResponse(
                {
                    "error": "restore_in_progress",
                    "detail": "الاستعادة جارية؛ أعد المحاولة بعد لحظات.",
                },
                status=503,
            )
        if write and not runtime.accepting_writes():
            return JsonResponse(
                {"error": "shutting_down", "detail": "التطبيق قيد الإغلاق؛ لم يُنفَّذ الطلب."},
                status=503,
            )
        return self.get_response(request)


def _close_request_connections() -> None:
    """يغلق اتصالات هذا الخيط بالقاعدة ما لم تكن داخل معاملة (اختبارات Django تلفّ كل اختبار في
    معاملة؛ في التشغيل لا معاملة مفتوحة بعد انتهاء العرض). `CONN_MAX_AGE` صفر فلا يُفقد شيء."""
    for conn in connections.all(initialized_only=True):
        if not conn.in_atomic_block:
            conn.close()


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


class JsonObjectBodyMiddleware:
    """كل طلب كتابة JSON إلى /api/ جسمه كائن: قائمة أو نص أو رقم → 400 قبل أي عرض (3-U5).

    لا مسار يقبل جسماً غير كائن؛ العروض كلها تقرأ `request.data.get(...)` فكان الجسم غير الكائن
    يصل إليها فيرد 500. الجسم الفارغ والرفع بغير JSON لا يُمسّان.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.method in ("POST", "PUT", "PATCH")
            and request.path.startswith("/api/")
            and request.content_type == "application/json"
            and request.body.strip()
        ):
            try:
                data = json.loads(request.body)
            except ValueError:
                data = {}  # JSON معطوب: يتركه DRF يرد عليه 400 كما كان
            if not isinstance(data, dict):
                return JsonResponse(
                    {"error": "invalid", "detail": "جسم الطلب كائن JSON"}, status=400
                )
        return self.get_response(request)
