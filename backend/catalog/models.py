"""الكتالوج الأدنى للمسار الرأسي. التوسعة (الفئات، التسعير الجمعي، التاريخ) في المرحلة 3."""

from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class Unit(models.Model):
    code = models.CharField(max_length=16, primary_key=True)
    name_ar = models.CharField(max_length=40)
    name_en = models.CharField(max_length=40, blank=True)

    class Meta:
        db_table = "catalog_unit"


class Category(UUIDModel):
    name_ar = models.CharField(max_length=80, unique=True)
    name_en = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "catalog_category"


class Product(UUIDModel):
    sku = models.CharField(max_length=40, unique=True)
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.PROTECT, related_name="products"
    )
    # رمز الصنف في باركود الموازين (PLU)؛ فريد إن وُجد
    scale_plu = models.CharField(max_length=6, unique=True, null=True, blank=True)
    name_ar = models.CharField(max_length=160)
    name_en = models.CharField(max_length=160, blank=True)
    base_unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="+")
    sale_price = models.BigIntegerField()  # جنيه للوحدة الأساسية
    is_weighed = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    reorder_level_milli = models.BigIntegerField(default=0)
    tracks_batches = models.BooleanField(default=False)  # معطّل في الإصدار الأول
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "catalog_product"


class ProductUnit(UUIDModel):
    """وحدة بيع/شراء بمعامل تحويل إلى الوحدة الأساسية (كرتونة = 12.000 عبوة → 12000)."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="units")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="+")
    factor_milli = models.BigIntegerField()
    sale_price = models.BigIntegerField()

    class Meta:
        db_table = "catalog_product_unit"
        constraints = [
            models.UniqueConstraint(fields=["product", "unit"], name="uq_product_unit"),
            models.CheckConstraint(condition=models.Q(factor_milli__gt=0), name="ck_factor_pos"),
        ]


class Barcode(models.Model):
    code = models.CharField(max_length=64, primary_key=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="barcodes")
    product_unit = models.ForeignKey(
        ProductUnit, null=True, blank=True, on_delete=models.CASCADE, related_name="barcodes"
    )

    class Meta:
        db_table = "catalog_barcode"


class PriceSource(models.TextChoices):
    MANUAL = "manual", "تعديل فردي"
    IMPORT = "import", "استيراد"
    BULK = "bulk", "إعادة تسعير جمعي"
    BULK_REVERSAL = "bulk_reversal", "عكس إعادة تسعير"


class PriceHistory(UUIDModel):
    """كل تغيير لسعر بيع صنف أو وحدة بيع: القديم والجديد ومن ومتى ولماذا."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="price_history")
    product_unit = models.ForeignKey(
        ProductUnit, null=True, blank=True, on_delete=models.CASCADE, related_name="price_history"
    )
    old_price = models.BigIntegerField()
    new_price = models.BigIntegerField()
    source = models.CharField(max_length=16, choices=PriceSource.choices)
    reason = models.CharField(max_length=200, blank=True)
    bulk_job_id = models.UUIDField(null=True, blank=True)  # BulkRepriceJob (يُضاف في 3أ)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    changed_at = models.DateTimeField(auto_now_add=True)
    # التسلسل العام للعمليات الجمعية: ترتيبها لا يعتمد على ساعة الجهاز (القسم 11)
    sequence = models.BigIntegerField(null=True, blank=True)

    class Meta:
        db_table = "catalog_price_history"
        ordering = ["-changed_at"]


class BulkRepriceJob(UUIDModel):
    """عملية إعادة تسعير جمعي قابلة للعكس كاملاً بأمر واحد (catalog/reprice.py)."""

    status = models.CharField(max_length=10, default="applied")  # applied | reversed
    scope = models.JSONField(
        default=dict
    )  # {"category_id": ..} | {"product_ids": [..]} | {"all": true}
    mode = models.CharField(max_length=8)  # percent | amount
    value = models.BigIntegerField()  # نسبة بالألف (مثلاً 100 = 10%) أو مبلغ بالجنيه للوحدة الأساسية
    rounding = models.PositiveSmallIntegerField(default=0)  # 0 | 10 | 50 | 100
    changes = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "catalog_bulk_reprice_job"
        ordering = ["-created_at"]
