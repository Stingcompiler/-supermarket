from django.conf import settings
from django.db import models

from backend.core.models import Document, UUIDModel


class Sale(Document):
    customer = models.ForeignKey(
        "parties.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="sales"
    )
    shift = models.ForeignKey("cash.Shift", on_delete=models.PROTECT, related_name="sales")
    subtotal = models.BigIntegerField()
    discount = models.BigIntegerField(default=0)
    rounding_diff = models.BigIntegerField(default=0)
    total = models.BigIntegerField()
    note = models.CharField(max_length=300, blank=True)

    class Meta(Document.Meta):
        db_table = "sales_sale"


class SaleLine(UUIDModel):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveSmallIntegerField()
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    product_unit = models.ForeignKey(
        "catalog.ProductUnit", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    qty_milli = models.BigIntegerField()  # بوحدة البيع المختارة
    unit_factor_milli = models.BigIntegerField()  # معامل التحويل وقت الاعتماد
    base_qty_milli = models.BigIntegerField()  # بالوحدة الأساسية (الكمية × المعامل)
    unit_price = models.BigIntegerField()
    discount = models.BigIntegerField(default=0)
    total = models.BigIntegerField()
    cost_milli = models.BigIntegerField()  # تكلفة الوحدة الأساسية وقت الاعتماد
    cost_provisional = models.BooleanField(default=False)  # بيع برصيد سالب: التكلفة آخر متوسط معروف

    class Meta:
        db_table = "sales_sale_line"
        ordering = ["line_no"]


class PaymentMethod(models.TextChoices):
    CASH = "cash", "نقد"
    BANK = "bank", "بنكك"
    CREDIT = "credit", "آجل"


class BankStatus(models.TextChoices):
    PENDING = "pending", "معلّق"
    CONFIRMED = "confirmed", "مؤكد"
    REJECTED = "rejected", "مرفوض"


class SalePayment(UUIDModel):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=8, choices=PaymentMethod.choices)
    amount = models.BigIntegerField()
    reference = models.CharField(max_length=80, blank=True)
    received_by = models.CharField(max_length=80, blank=True)  # المستلم الفعلي للتحويل
    bank_status = models.CharField(max_length=10, choices=BankStatus.choices, null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    receipt = models.ForeignKey(
        "ledger.CustomerReceipt", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        db_table = "sales_sale_payment"
