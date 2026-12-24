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


class ReturnSettlement(models.TextChoices):
    REDUCE_DEBT = "reduce_debt", "تخفيض الدين"
    CASH_REFUND = "cash_refund", "رد نقدي"
    CUSTOMER_CREDIT = "customer_credit", "رصيد مقدم للعميل"


class SalesReturn(Document):
    """مرتجع من فاتورة معتمدة بكمياتها المتبقية القابلة للرد. المخزون يعود بتكلفة بند البيع."""

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="returns")
    shift = models.ForeignKey(
        "cash.Shift", null=True, blank=True, on_delete=models.PROTECT, related_name="returns"
    )
    reason = models.CharField(max_length=200)
    total = models.BigIntegerField()
    reduce_debt = models.BigIntegerField(default=0)
    cash_refund = models.BigIntegerField(default=0)
    customer_credit = models.BigIntegerField(default=0)

    class Meta(Document.Meta):
        db_table = "sales_return"


class SalesReturnLine(UUIDModel):
    sales_return = models.ForeignKey(SalesReturn, on_delete=models.CASCADE, related_name="lines")
    sale_line = models.ForeignKey(SaleLine, on_delete=models.PROTECT, related_name="returns")
    qty_milli = models.BigIntegerField()  # بوحدة البيع الأصلية
    base_qty_milli = models.BigIntegerField()
    amount = models.BigIntegerField()  # قيمة المرتجع بسعر البيع التاريخي بعد خصم البند
    cost_milli = models.BigIntegerField()  # تكلفة بند البيع الأصلية

    class Meta:
        db_table = "sales_return_line"


class PosDraft(models.Model):
    """السلة الجارية والفواتير المعلّقة (صف واحد: متجر واحد وجهاز بيع واحد). مسودة عرض لا مستند."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    payload = models.JSONField(default=dict)
    # آخر سلة أُرسلت للاعتماد ومفتاحها: تمنع استرجاع سلة بيعت فعلاً
    posting_cart_id = models.CharField(max_length=64, blank=True)
    posting_key = models.CharField(max_length=128, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "sales_pos_draft"
