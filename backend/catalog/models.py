"""الكتالوج الأدنى للمسار الرأسي. التوسعة (الفئات، التسعير الجمعي، التاريخ) في المرحلة 3."""

from django.db import models

from backend.core.models import UUIDModel


class Unit(models.Model):
    code = models.CharField(max_length=16, primary_key=True)
    name_ar = models.CharField(max_length=40)
    name_en = models.CharField(max_length=40, blank=True)

    class Meta:
        db_table = "catalog_unit"


class Product(UUIDModel):
    sku = models.CharField(max_length=40, unique=True)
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
