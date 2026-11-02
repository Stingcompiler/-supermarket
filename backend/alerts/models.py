"""التنبيهات والأصوات (أمر العمل القسم 8).

`AlertOccurrence` نشط واحد فقط لكل مفتاح حالة (rule, subject_id, reason) عبر قيد جزئي:
الحالة المستمرة لا تُنشئ صفاً جديداً ولا تعيد الصوت. «مقروء» (AlertReadState) ≠ «محلول».
"""

from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class Level(models.TextChoices):
    BLOCKING = "blocking", "مانع"
    APPROVAL = "approval", "يحتاج موافقة"
    FOLLOW_UP = "follow_up", "متابعة"
    INFO = "info", "معلوماتي"


# ترتيب الأهمية: الأعلى أولاً
LEVEL_RANK = {Level.BLOCKING: 4, Level.APPROVAL: 3, Level.FOLLOW_UP: 2, Level.INFO: 1}
# الدرجات الحرجة لا تُكتم
CRITICAL_LEVELS = {Level.BLOCKING, Level.APPROVAL}


class AlertRule(models.Model):
    code = models.CharField(max_length=40, primary_key=True)
    name_ar = models.CharField(max_length=120)
    level = models.CharField(max_length=10, choices=Level.choices)
    roles = models.JSONField(default=list)  # رموز الأدوار المستلمة
    enabled = models.BooleanField(default=True)
    params = models.JSONField(default=dict)

    class Meta:
        db_table = "alerts_rule"


class AlertOccurrence(UUIDModel):
    rule = models.ForeignKey(AlertRule, on_delete=models.PROTECT, related_name="occurrences")
    subject_id = models.CharField(max_length=64, blank=True)
    reason = models.CharField(max_length=64, blank=True)
    level = models.CharField(max_length=10, choices=Level.choices)
    title = models.CharField(max_length=200)
    detail = models.JSONField(default=dict)
    # مستخدم بعينه (مثل منفّذ النسخة)؛ إن غاب فالمستلمون أدوار القاعدة
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    announce_seq = models.BigIntegerField(db_index=True)  # يُمنح مرة واحدة عند الإنشاء
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    seen_count = models.PositiveIntegerField(default=1)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=20, blank=True)  # auto | approved | event
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    resolution_note = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "alerts_occurrence"
        ordering = ["-announce_seq"]
        constraints = [
            models.UniqueConstraint(
                fields=["rule", "subject_id", "reason"],
                condition=models.Q(resolved_at__isnull=True),
                name="uq_alert_active_state",
            )
        ]


class AlertReadState(models.Model):
    occurrence = models.ForeignKey(AlertOccurrence, on_delete=models.CASCADE, related_name="reads")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "alerts_read_state"
        constraints = [models.UniqueConstraint(fields=["occurrence", "user"], name="uq_alert_read")]


class SoundAsset(UUIDModel):
    name = models.CharField(max_length=120)
    # افتراضي مضمّن: اسم الملف داخل الحزمة؛ مستورد: مسار نسبي داخل media/sounds/
    file = models.CharField(max_length=200)
    builtin = models.BooleanField(default=False)
    content_type = models.CharField(max_length=40)
    size_bytes = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "alerts_sound_asset"


class SoundSetting(models.Model):
    """صوت كل درجة. سطر لكل درجة؛ غياب الصوت = الافتراضي المضمّن."""

    level = models.CharField(max_length=10, choices=Level.choices, primary_key=True)
    sound = models.ForeignKey(
        SoundAsset, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    volume = models.PositiveSmallIntegerField(default=80)  # 0–100
    muted = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "alerts_sound_setting"
