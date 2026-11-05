"""مستندات الشراء. المسودة قابلة للتعديل والحذف ولا تمس المخزون ولا الأرصدة.

الاعتماد (posting) وحقوله يملؤها `services/posting.py` في نقطة 3أ: الرقم، التسلسل،
من اعتمد ومتى، مفتاح التكرار، والقيم التاريخية للتكلفة.
"""

from django.conf import settings
from django.db import models

from backend.core.models import DocumentStatus, UUIDModel


class DraftableDocument(UUIDModel):
    """مثل core.Document لكن حقول الاعتماد فارغة حتى الاعتماد (المسودة لا رقم لها)."""

    number = models.CharField(max_length=20, unique=True, null=True, blank=True)
    status = models.CharField(
        max_length=10, choices=DocumentStatus.choices, default=DocumentStatus.DRAFT
    )
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    sequence = models.BigIntegerField(null=True, blank=True, db_index=True)
    run_id = models.CharField(max_length=32, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    reversal_reason = models.CharField(max_length=200, blank=True)
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )

    class Meta:
        abstract = True


class Purchase(DraftableDocument):
    supplier = models.ForeignKey(
        "parties.Supplier", on_delete=models.PROTECT, related_name="purchases"
    )
    supplier_ref = models.CharField(max_length=60, blank=True)  # رقم فاتورة المورد
    invoice_date = models.DateField()
    note = models.CharField(max_length=300, blank=True)
    total = models.BigIntegerField(default=0)  # يُحسب في الخادم (عرض للمسودة، نهائي عند الاعتماد)

    class Meta:
        db_table = "purchases_purchase"
        ordering = ["-created_at"]


class PurchaseLine(UUIDModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name="lines")
    line_no = models.PositiveSmallIntegerField()
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    product_unit = models.ForeignKey(
        "catalog.ProductUnit", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    qty_milli = models.BigIntegerField()  # بوحدة الشراء
    unit_factor_milli = models.BigIntegerField(default=1000)  # يُثبَّت عند الاعتماد
    unit_cost = models.BigIntegerField()  # جنيه لوحدة الشراء
    total = models.BigIntegerField(default=0)

    class Meta:
        db_table = "purchases_purchase_line"
        ordering = ["line_no"]


class PurchaseReturn(DraftableDocument):
    purchase = models.ForeignKey(Purchase, on_delete=models.PROTECT, related_name="returns")
    reason = models.CharField(max_length=200)
    total = models.BigIntegerField(default=0)

    class Meta:
        db_table = "purchases_purchase_return"
        ordering = ["-created_at"]


class PurchaseReturnLine(UUIDModel):
    purchase_return = models.ForeignKey(
        PurchaseReturn, on_delete=models.CASCADE, related_name="lines"
    )
    purchase_line = models.ForeignKey(PurchaseLine, on_delete=models.PROTECT, related_name="+")
    qty_milli = models.BigIntegerField(default=0)  # بوحدة الشراء الأصلية (للعرض إن أُدخل بالأساسية)
    # بالوحدة الأساسية (عبوة من كرتونة، غرام من شوال؛ 3-U2). None في المسودة = أُدخل بوحدة الشراء
    # ويُحسب عند الاعتماد؛ المعتمد يحمله دائماً ومنه يُحسب المتبقي القابل للرد.
    base_qty_milli = models.BigIntegerField(null=True, blank=True)
    # ما قُيِّد للمورد عن هذا البند عند الاعتماد (قيمة البند المكرر في المرتجع على أول سطر له)؛
    # منه يُحسب المرتجع التالي تراكمياً فلا يتجاوز المجموع إجمالي البند مهما كان مقياس السابق (3-V1)
    amount = models.BigIntegerField(default=0)

    class Meta:
        db_table = "purchases_purchase_return_line"


class PaymentMethod(models.TextChoices):
    CASH = "cash", "نقد"
    BANK = "bank", "تحويل"


class SupplierPayment(DraftableDocument):
    supplier = models.ForeignKey(
        "parties.Supplier", on_delete=models.PROTECT, related_name="payments"
    )
    amount = models.BigIntegerField()
    method = models.CharField(max_length=8, choices=PaymentMethod.choices)
    reference = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "purchases_supplier_payment"
        ordering = ["-created_at"]
