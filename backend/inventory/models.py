"""حركات المخزون (مصدر الحقيقة) والرصيد المشتق."""

from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class MovementKind(models.TextChoices):
    OPENING = "opening", "رصيد افتتاحي"
    SALE = "sale", "بيع"
    SALE_REVERSAL = "sale_reversal", "عكس بيع"
    PURCHASE = "purchase", "شراء"
    ADJUSTMENT = "adjustment", "تسوية"


class StockMovement(UUIDModel):
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="movements"
    )
    qty_milli = models.BigIntegerField()  # موجب دخول، سالب خروج
    cost_milli = models.BigIntegerField()  # تكلفة الوحدة الأساسية وقت الحركة (جنيه × 1000)
    kind = models.CharField(max_length=16, choices=MovementKind.choices)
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
