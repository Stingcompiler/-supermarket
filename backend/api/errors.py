"""تحويل أخطاء النواة إلى ردود HTTP بنص عربي ثابت الشكل: {error, detail, ...extra}."""

import decimal

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from backend.backup.errors import BackupError, WrongKeyError
from backend.core.money import MoneyError
from backend.ledger.allocation import AllocationError
from backend.services import exceptions as E

_STATUS = {
    E.IdempotencyConflict: status.HTTP_409_CONFLICT,
    E.PermissionDeniedError: status.HTTP_403_FORBIDDEN,
}


def _json_safe(extra: dict) -> dict:
    return {
        k: (str(v) if not isinstance(v, (int, str, float, bool, type(None))) else v)
        for k, v in extra.items()
    }


def handler(exc, context):
    if isinstance(exc, E.PostingError):
        code = _STATUS.get(type(exc), status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(
            {"error": exc.code, "detail": exc.message, **_json_safe(exc.extra)}, status=code
        )
    if isinstance(exc, WrongKeyError):
        return Response({"error": "wrong_key", "detail": str(exc)}, status=422)
    if isinstance(exc, BackupError):
        return Response({"error": "backup_error", "detail": str(exc)}, status=422)
    if isinstance(exc, (MoneyError, AllocationError)):
        return Response({"error": "invalid", "detail": str(exc)}, status=422)
    if isinstance(exc, ObjectDoesNotExist):
        # `Model.objects.get` لمعرّف غير موجود في أي مسار (4-S4): ليس عطلاً في الخادم
        return Response({"error": "not_found", "detail": "العنصر المطلوب غير موجود"}, status=404)
    if isinstance(exc, (OverflowError, decimal.InvalidOperation)):
        # عدد يتجاوز ما تحفظه القاعدة (10^30 مثلاً) يصل إلى الكتابة أو الحساب (3-U5)؛ المعاملة تُرجَع
        return Response({"error": "invalid", "detail": "رقم خارج النطاق المقبول"}, status=400)
    if isinstance(exc, DjangoValidationError):  # معرّف بصيغة خاطئة يصل إلى الاستعلام
        return Response({"error": "invalid", "detail": "قيمة غير صالحة"}, status=400)
    response = exception_handler(exc, context)
    if response is not None and isinstance(response.data, dict) and "detail" in response.data:
        response.data = {"error": getattr(exc, "default_code", "error"), **response.data}
    return response
