"""سجلات النسخ والاستعادة والاستيراد. المنطق في وحدات هذه الحزمة."""

from django.conf import settings
from django.db import models

from backend.core.models import UUIDModel


class JobStatus(models.TextChoices):
    RUNNING = "running", "جارٍ"
    SUCCEEDED = "succeeded", "ناجحة"
    FAILED = "failed", "فاشلة"


class BackupTrigger(models.TextChoices):
    MANUAL = "manual", "يدوي"
    SHIFT_CLOSE = "shift_close", "إغلاق وردية"
    SCHEDULED = "scheduled", "دوري"


class BackupJob(UUIDModel):
    status = models.CharField(max_length=10, choices=JobStatus.choices, default=JobStatus.RUNNING)
    trigger = models.CharField(max_length=12, choices=BackupTrigger.choices)
    destination_dir = models.CharField(max_length=500)
    destination_volume_id = models.CharField(max_length=80, blank=True)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "backup_job"
        ordering = ["-started_at"]


class BackupArtifact(UUIDModel):
    job = models.OneToOneField(BackupJob, on_delete=models.PROTECT, related_name="artifact")
    backup_id = models.UUIDField(unique=True)
    path = models.CharField(max_length=500)
    size_bytes = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    last_sequence = models.BigIntegerField()
    schema_version = models.PositiveIntegerField()
    app_version = models.CharField(max_length=20)
    created_at = models.DateTimeField()
    deleted_at = models.DateTimeField(null=True, blank=True)  # حذفتها سياسة الاحتفاظ

    class Meta:
        db_table = "backup_artifact"
        ordering = ["-created_at"]


class RestoreEvent(UUIDModel):
    backup_id = models.UUIDField()
    source_path = models.CharField(max_length=500)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    performed_at = models.DateTimeField(auto_now_add=True)
    previous_run_id = models.CharField(max_length=32, blank=True)
    safety_copy_path = models.CharField(max_length=500, blank=True)
    result = models.CharField(max_length=20)
    detail = models.CharField(max_length=500, blank=True)

    class Meta:
        db_table = "backup_restore_event"


class ImportRecord(UUIDModel):
    """نسخة مستوردة في وضع المدير؛ `backup_id` فريد فلا يتضاعف الاستيراد."""

    backup_id = models.UUIDField(unique=True)
    path = models.CharField(max_length=500)
    backup_created_at = models.DateTimeField()
    last_sequence = models.BigIntegerField()
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "backup_import_record"
