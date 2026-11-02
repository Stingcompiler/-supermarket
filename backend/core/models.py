"""النماذج الأساسية المشتركة: المتجر، التسلسل، سجل التكرار، التدقيق، وأساس المستند."""

from django.conf import settings
from django.db import models

from .ids import uuid7


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)

    class Meta:
        abstract = True


class Store(UUIDModel):
    """متجر واحد لكل تثبيت (صف واحد)."""

    name = models.CharField(max_length=120)
    name_latin = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    address = models.CharField(max_length=200, blank=True)
    # ملح Argon2id الثابت للمتجر: يُولَّد مرة عند الإعداد ويُكتب في manifest كل نسخة.
    kdf_salt = models.BinaryField(max_length=16)
    setup_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # باركود الموازين EAN-13: بادئة (مثل 20–29) + PLU + قيمة + رقم تحقق
    scale_prefixes = models.CharField(max_length=40, default="20,21,22,23,24,25,26,27,28,29")
    scale_plu_digits = models.PositiveSmallIntegerField(default=5)
    # السماح بالرصيد السالب: معطّل افتراضياً؛ عند التفعيل يحتاج البيع اعتماد مشرف ويُعلَّم الربح مؤقتاً
    allow_negative_stock = models.BooleanField(default=False)
    # هوية المتجر (أمر العمل 9): يخصصها المالك/المدير؛ التوقيع خارجها ولا يُحذف
    welcome_text = models.CharField(max_length=160, blank=True)
    logo = models.CharField(max_length=200, blank=True)  # مسار نسبي داخل media/
    identity_color = models.CharField(max_length=7, blank=True)  # #RRGGBB
    identity_image = models.CharField(max_length=200, blank=True)  # مسار نسبي داخل media/
    identity_overlay = models.PositiveSmallIntegerField(default=40)  # طبقة تباين 0–80٪
    scale_value_mode = models.CharField(
        max_length=8,
        default="weight",
        choices=[("weight", "وزن بالجرام"), ("price", "سعر بالجنيه")],
    )

    class Meta:
        db_table = "core_store"


class Sequence(models.Model):
    """تسلسل تصاعدي لكل نطاق: `global` للحركات، ونطاق لكل نوع مستند (SAL، RCT، SHF، OPN)."""

    scope = models.CharField(max_length=16, primary_key=True)
    last = models.BigIntegerField(default=0)

    class Meta:
        db_table = "core_sequence"


class IdempotencyRecord(models.Model):
    key = models.CharField(max_length=128, primary_key=True)
    kind = models.CharField(max_length=32)
    payload_hash = models.CharField(max_length=64)
    document_id = models.UUIDField(null=True)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_idempotency"


class AuditEvent(UUIDModel):
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=64)
    target_type = models.CharField(max_length=64)
    target_id = models.UUIDField(null=True)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "core_audit_event"
        ordering = ["sequence"]


class DocumentStatus(models.TextChoices):
    DRAFT = "draft", "مسودة"
    POSTED = "posted", "معتمد"
    REVERSED = "reversed", "معكوس"


class Document(UUIDModel):
    """أساس كل مستند تجاري: رقم مقروء، حالة، مفتاح تكرار، من اعتمد ومتى، وعكسه."""

    number = models.CharField(max_length=20, unique=True)
    status = models.CharField(
        max_length=10, choices=DocumentStatus.choices, default=DocumentStatus.POSTED
    )
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    posted_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    reversal_reason = models.CharField(max_length=200, blank=True)
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )

    class Meta:
        abstract = True
        ordering = ["sequence"]

    @property
    def is_reversal(self) -> bool:
        return self.reversal_of_id is not None
