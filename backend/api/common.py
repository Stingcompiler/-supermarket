from rest_framework import serializers
from rest_framework.exceptions import ValidationError

IDEMPOTENCY_HEADER = "HTTP_IDEMPOTENCY_KEY"


def idempotency_key(request) -> str:
    key = request.META.get(IDEMPOTENCY_HEADER, "").strip()
    if not key or len(key) > 128:
        raise ValidationError({"detail": "ترويسة Idempotency-Key مطلوبة (حتى 128 حرفاً)"})
    return key


def strict_int(name: str, minimum: int | None = 0, **field_kwargs):
    """حقل عدد صحيح يرفض 12.5 و"12" (المال أعداد صحيحة فقط)."""

    class _Int(serializers.Field):
        def to_internal_value(self, data):
            if isinstance(data, bool) or not isinstance(data, int):
                raise ValidationError(f"{name} عدد صحيح فقط")
            if minimum is not None and data < minimum:
                raise ValidationError(f"{name} لا يقل عن {minimum}")
            return data

        def to_representation(self, value):
            return value

    return _Int(**field_kwargs)
