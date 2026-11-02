"""حركات المخزون (مصدر الحقيقة) والرصيد المشتق."""

from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class MovementKind(models.TextChoices):
    OPENING = "opening", "رصيد افتتاحي"
    SALE = "sale", "بيع"
    SALE_REVERSAL = "sale_reversal", "عكس بيع"
    SALE_RETURN = "sale_return", "مرتجع بيع"
    PURCHASE = "purchase", "شراء"
    PURCHASE_RETURN = "purchase_return", "مرتجع شراء"
    ADJUSTMENT = "adjustment", "تسوية"
    ADJUSTMENT_REVERSAL = "adjustment_reversal", "عكس تسوية"


class StockMovement(UUIDModel):
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="movements"
    )
    qty_milli = models.BigIntegerField()  # موجب دخول، سالب خروج
    cost_milli = models.BigIntegerField()  # تكلفة الوحدة الأساسية وقت الحركة (جنيه × 1000)
    kind = models.CharField(max_length=24, choices=MovementKind.choices)
    document_type = models.CharField(max_length=32)
    document_id = models.UUIDField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_stock_movement"
        ordering = ["sequence"]
        indexes = [models.Index(fields=["document_type", "document_id"])]


class StockBalance(models.Model):
    """مشتق من الحركات؛ `rebuild_balances` يعيد بناءه."""

    product = models.OneToOneField(
        "catalog.Product", primary_key=True, on_delete=models.CASCADE, related_name="balance"
    )
    qty_milli = models.BigIntegerField(default=0)
    avg_cost_milli = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_stock_balance"


class AdjustmentReason(models.TextChoices):
    DAMAGED = "damaged", "تالف"
    EXPIRED = "expired", "منتهي الصلاحية"
    LOST = "lost", "فقد"
    COUNT = "count", "فرق جرد"
    OTHER = "other", "أخرى"


class InventoryCount(UUIDModel):
    """جلسة جرد: وقت مرجعي ولقطة الرصيد المسجَّل عند البدء. الاعتماد (3أ) ينشئ تسويات بالفرق."""

    number = models.CharField(max_length=20, unique=True, null=True, blank=True)
    status = models.CharField(max_length=10, default="draft")  # draft | posted | cancelled
    reference_at = models.DateTimeField()
    reference_sequence = models.BigIntegerField()  # آخر تسلسل عند بدء الجلسة
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)

    class Meta:
        db_table = "inventory_count"
        ordering = ["-created_at"]


class InventoryCountLine(UUIDModel):
    count = models.ForeignKey(InventoryCount, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    system_qty_milli = models.BigIntegerField()  # المسجَّل عند بدء الجلسة
    counted_qty_milli = models.BigIntegerField(null=True, blank=True)  # يُدخله الإنسان
    reason = models.CharField(
        max_length=10, choices=AdjustmentReason.choices, default=AdjustmentReason.COUNT
    )
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = "inventory_count_line"
        constraints = [
            models.UniqueConstraint(fields=["count", "product"], name="uq_count_product")
        ]


class Adjustment(UUIDModel):
    """تسوية مخزون (تالف/منتهي/فقد/فرق جرد). المسودة لا تمس المخزون؛ الاعتماد في 3أ."""

    number = models.CharField(max_length=20, unique=True, null=True, blank=True)
    status = models.CharField(max_length=10, default="draft")  # draft | posted | reversed
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="adjustments"
    )
    qty_milli = models.BigIntegerField()  # سالب نقص، موجب زيادة
    reason = models.CharField(max_length=10, choices=AdjustmentReason.choices)
    note = models.CharField(max_length=200, blank=True)
    count_line = models.OneToOneField(
        InventoryCountLine,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="adjustment",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    sequence = models.BigIntegerField(null=True, blank=True)
    cost_milli = models.BigIntegerField(null=True, blank=True)  # يُثبَّت عند الاعتماد
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)

    class Meta:
        db_table = "inventory_adjustment"
        ordering = ["-created_at"]
