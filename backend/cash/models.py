from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class ShiftStatus(models.TextChoices):
    OPEN = "open", "مفتوحة"
    CLOSED = "closed", "مغلقة"


class Shift(UUIDModel):
    number = models.CharField(max_length=20, unique=True)
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    opened_at = models.DateTimeField()
    opening_cash = models.BigIntegerField()
    status = models.CharField(max_length=8, choices=ShiftStatus.choices, default=ShiftStatus.OPEN)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "cash_shift"
        ordering = ["sequence"]


class CashKind(models.TextChoices):
    OPENING = "opening", "رصيد افتتاحي"
    SALE_CASH = "sale_cash", "بيع نقدي"
    COLLECTION_CASH = "collection_cash", "تحصيل نقدي"
    REFUND = "refund", "رد نقدي"
    EXPENSE = "expense", "مصروف"
    WITHDRAWAL = "withdrawal", "سحب"
    SUPPLIER_PAYMENT = "supplier_payment", "دفعة لمورد"


class CashMovement(UUIDModel):
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="movements")
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    kind = models.CharField(max_length=20, choices=CashKind.choices)
    amount = models.BigIntegerField()  # موجب يدخل الدرج، سالب يخرج
    document_type = models.CharField(max_length=32, blank=True)
    document_id = models.UUIDField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cash_movement"
        ordering = ["sequence"]


class ShiftClose(models.Model):
    """ملخص ثابت عند الإغلاق؛ لا يُعاد حسابه."""

    shift = models.OneToOneField(
        Shift, primary_key=True, on_delete=models.CASCADE, related_name="close"
    )
    expected_cash = models.BigIntegerField()
    counted_cash = models.BigIntegerField()
    difference = models.BigIntegerField()
    reason = models.CharField(max_length=300, blank=True)
    summary = models.JSONField(default=dict)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    closed_at = models.DateTimeField()

    class Meta:
        db_table = "cash_shift_close"
