"""مركز النسخ: الوجهات، الإنشاء، السجل، فتح نسخة للقراءة، الاستعادة."""

import logging
from pathlib import Path

from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.models import RoleCode, User
from backend.backup import archive, crypto, reader, restore, retention
from backend.backup.errors import BackupError, CorruptArchiveError, WrongKeyError
from backend.backup.models import BackupArtifact, BackupJob, BackupTrigger, JobStatus
from backend.core import dbswitch, runtime, store_settings
from backend.core.models import Store
from backend.core.version import SCHEMA_VERSION
from backend.platform import paths, volumes

from . import permissions as P
from .auth import end_session, start_session
from .views_auth import key_fingerprint, user_json

log = logging.getLogger(__name__)
BACKUP_FOLDER = "RafBackups"


def _job_json(j: BackupJob) -> dict:
    art = getattr(j, "artifact", None)
    return {
        "id": str(j.id),
        "status": j.status,
        "trigger": j.trigger,
        "destination": j.destination_dir,
        "volume_id": j.destination_volume_id,
        "started_at": j.started_at.isoformat(),
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
        "error": j.error,
        "started_by": j.started_by.display_name if j.started_by else "",
        "artifact": {
            "path": art.path,
            "size_bytes": art.size_bytes,
            "last_sequence": art.last_sequence,
            "backup_id": str(art.backup_id),
            "deleted_at": art.deleted_at.isoformat() if art.deleted_at else None,
        }
        if art
        else None,
    }


def _key_for_backup(store: Store, phrase_text: str | None) -> bytes:
    key = crypto.load_device_key(store.id)
    if key is not None:
        return key
    if not phrase_text:
        raise BackupError("مفتاح النسخ غير محفوظ على هذا الجهاز؛ أدخل عبارة الاسترداد مرة واحدة")
    key = crypto.derive_key(phrase_text, bytes(store.kdf_salt))
    fp = store_settings.load()["backup_key_fingerprint"]
    if fp and key_fingerprint(key) != fp:
        raise WrongKeyError("عبارة الاسترداد لا تطابق هذا المتجر")
    crypto.store_device_key(store.id, key)
    store_settings.update(backup_key_fingerprint=key_fingerprint(key))
    return key


def _resolve_destination(dest: str) -> tuple[Path, str]:
    if dest == "local":
        return paths.backups_dir(), ""
    root = volumes.resolve(dest)
    if root is None:
        raise BackupError("الفلاشة المحددة غير متصلة. صِلها ثم أعد المحاولة.")
    return Path(root) / BACKUP_FOLDER, dest


def run_backup(user, destination: str, trigger: str, phrase_text: str | None = None) -> dict:
    from backend.alerts import engine as alerts

    store = Store.objects.get()
    try:
        key = _key_for_backup(store, phrase_text)
        dest_dir, volume_id = _resolve_destination(destination)
    except BackupError as exc:
        # فشل قبل بدء الكتابة (فلاشة غير متصلة، مفتاح غائب): سجل فشل صريح دون أي ملف
        job = BackupJob.objects.create(
            trigger=trigger,
            destination_dir="local" if destination == "local" else destination,
            destination_volume_id="" if destination == "local" else destination,
            started_by=user,
            status=JobStatus.FAILED,
            error=str(exc)[:500],
            finished_at=timezone.now(),
        )
        alerts.on_backup_job(job)
        raise
    try:
        art = archive.create_backup(
            dest_dir, key, store=store, trigger=trigger, actor=user, volume_id=volume_id
        )
    except BackupError:
        # create_backup سجّل الفشل بنفسه في BackupJob
        alerts.on_backup_job(BackupJob.objects.filter(started_by=user).first())
        raise
    alerts.on_backup_job(art.job)
    out = _job_json(art.job)
    out["retention"] = retention.apply_after_backup(art)
    return out


def backup_after_shift_close(user) -> list[dict]:
    """نسخة محلية دائماً، ثم الفلاشة الافتراضية إن كانت متصلة. النتيجة الحقيقية لكلٍّ."""
    results = []
    targets = ["local"]
    volume_id = store_settings.load()["backup_volume_id"]
    if volume_id:
        targets.append(volume_id)
    for target in targets:
        try:
            results.append(
                {
                    "destination": target,
                    "ok": True,
                    "job": run_backup(user, target, BackupTrigger.SHIFT_CLOSE),
                }
            )
        except BackupError as exc:
            log.warning("backup after shift close failed (%s): %s", target, exc)
            results.append({"destination": target, "ok": False, "detail": str(exc)})
    return results


class BackupStatusView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        store = Store.objects.first()
        last = (
            BackupArtifact.objects.filter(deleted_at__isnull=True).order_by("-created_at").first()
        )
        return Response(
            {
                "device_key_present": bool(store and crypto.load_device_key(store.id)),
                "default_volume_id": store_settings.load()["backup_volume_id"],
                "last_success": {
                    "at": last.created_at.isoformat(),
                    "path": last.path,
                    "size_bytes": last.size_bytes,
                }
                if last
                else None,
                "jobs": [
                    _job_json(j)
                    for j in BackupJob.objects.select_related("started_by", "artifact")[:20]
                ],
            }
        )


class DestinationsView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        local = paths.backups_dir()
        return Response(
            {
                "local": {"path": str(local)},
                "volumes": [v.__dict__ for v in volumes.list_removable()],
                "default_volume_id": store_settings.load()["backup_volume_id"],
            }
        )

    def put(self, request):
        if request.user.role_id not in P.SUPERVISOR:
            return Response(
                {"error": "permission_denied", "detail": "للمدير أو المالك"}, status=403
            )
        store_settings.update(backup_volume_id=str(request.data.get("volume_id") or ""))
        return Response({"default_volume_id": store_settings.load()["backup_volume_id"]})


class RetentionView(APIView):
    """سياسة الاحتفاظ (أيام/أسابيع/أشهر). القراءة للجميع، التعديل للمالك والمدير."""

    permission_classes = [P.roles(P.SUPERVISOR, safe_allowed=P.READ_ALL)]

    def get(self, request):
        return Response(retention.from_settings().__dict__)

    def put(self, request):
        values = {}
        for name in ("daily", "weekly", "monthly"):
            v = request.data.get(name)
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= retention.MAX_KEEP:
                return Response(
                    {
                        "error": "invalid",
                        "detail": f"{name}: عدد صحيح من 0 إلى {retention.MAX_KEEP}",
                    },
                    status=422,
                )
            values[name] = v
        store_settings.update(backup_retention=values)
        from .audit import record

        record(request.user, "backup.retention", "settings", None, values)
        return Response(retention.from_settings().__dict__)


class CreateBackupView(APIView):
    permission_classes = [P.perm("backup.create")]  # الكاشير المفوَّض ينشئ نسخة دون معرفة العبارة

    def post(self, request):
        dest = str(request.data.get("destination") or "local")
        try:
            job = run_backup(request.user, dest, BackupTrigger.MANUAL, request.data.get("phrase"))
        except BackupError as exc:
            last = BackupJob.objects.select_related("started_by").first()
            return Response(
                {
                    "error": "backup_failed",
                    "detail": str(exc),
                    "job": _job_json(last) if last else None,
                },
                status=422,
            )
        return Response(job, status=201)


def _summary(m, store: Store | None) -> dict:
    return {
        "backup_id": m.backup_id,
        "store_id": m.store_id,
        "store_name": m.store_name,
        "created_at": m.created_at,
        "app_version": m.app_version,
        "schema_version": m.schema_version,
        "last_sequence": m.last_sequence,
        "size_bytes": m.payload_size,
        "same_store": store is None or str(store.id) == m.store_id,
        "compatible": m.schema_version <= SCHEMA_VERSION,
        "current_store": store.name if store else None,
    }


def _flag(value) -> bool:
    """موافقة صريحة فقط: true منطقياً أو "true"/"1" نصاً؛ "false" و"0" و"no" ليست موافقة."""
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "1"))


def _no_store_or_owner(request) -> bool:
    store = Store.objects.first()
    if store is None or not store.setup_completed:
        return True
    user = request.user
    return getattr(user, "is_authenticated", False) and user.role_id == RoleCode.OWNER


class InspectView(APIView):
    """قراءة manifest فقط (قبل طلب العبارة). مسموح قبل الإعداد للاستعادة ووضع المدير."""

    permission_classes = [AllowAny]

    def post(self, request):
        path = Path(str(request.data.get("path", "")))
        try:
            m = restore.inspect(path)
        except CorruptArchiveError as exc:
            return Response({"error": "invalid_file", "detail": str(exc)}, status=422)
        return Response(_summary(m, Store.objects.first()))


class RestoreView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not _no_store_or_owner(request):
            return Response(
                {"error": "permission_denied", "detail": "الاستعادة للمالك فقط"}, status=403
            )
        path = Path(str(request.data.get("path", "")))
        m = restore.inspect(path)
        store = Store.objects.first()
        summary = _summary(m, store)
        if not summary["compatible"]:
            return Response(
                {"error": "incompatible", "detail": "النسخة من إصدار أحدث من التطبيق"}, status=422
            )
        if (
            store
            and store.setup_completed
            and not summary["same_store"]
            and not _flag(request.data.get("allow_other_store"))
        ):
            return Response(
                {"error": "other_store", "detail": "النسخة لمتجر مختلف", **summary}, status=409
            )
        if str(request.data.get("confirm_store_name", "")).strip() != m.store_name.strip():
            return Response(
                {"error": "confirm_mismatch", "detail": "اكتب اسم المتجر كما يظهر للتأكيد"},
                status=422,
            )
        key = restore.key_from_phrase(m, str(request.data.get("phrase", "")))
        performer = request.user if getattr(request.user, "is_authenticated", False) else None
        event = restore.restore_live(path, key, performed_by=performer)
        store_settings.update(backup_key_fingerprint=key_fingerprint(key))
        end_session(request)
        return Response(
            {
                "result": event.result,
                "safety_copy": event.safety_copy_path,
                "restart_required": True,
                **summary,
            }
        )


class ReaderOpenView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        store = Store.objects.first()
        if store and store.setup_completed:
            user = request.user
            if not getattr(user, "is_authenticated", False) or user.role_id not in P.SUPERVISOR:
                return Response(
                    {"error": "permission_denied", "detail": "للمالك أو المدير"}, status=403
                )
        path = Path(str(request.data.get("path", "")))
        m = restore.inspect(path)
        if m.schema_version > SCHEMA_VERSION:
            return Response(
                {"error": "incompatible", "detail": "النسخة من إصدار أحدث من التطبيق"}, status=422
            )
        newer = reader.newer_imports(m)
        confirmed = _flag(request.data.get("confirm_older"))
        if newer and not confirmed:
            # أمر العمل 7.4: استيراد أقدم من الموجود يحذّر ويطلب تأكيداً
            return Response(
                {
                    "error": "older_backup",
                    "detail": "النسخة أقدم من نسخة سبق فتحها على هذا الجهاز",
                    "newer": newer[0],
                },
                status=409,
            )
        key = restore.key_from_phrase(m, str(request.data.get("phrase", "")))
        root, imported = reader.import_for_reader(path, key)
        info = {
            "backup_id": m.backup_id,
            "store_name": m.store_name,
            "data_as_of": m.created_at,
            "imported_now": imported,
            "path": str(path),
            "last_sequence": m.last_sequence,
        }
        dbswitch.enter_reader(root / "store.db", info)
        # الدخول بعبارة الاسترداد = صلاحية المالك داخل النسخة
        owner = (
            User.objects.select_related("role")
            .filter(role_id=RoleCode.OWNER, is_active=True)
            .first()
        )
        if owner:
            start_session(request, owner)
        return Response({"reader": info, "user": user_json(owner) if owner else None})


class ReaderExitView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if runtime.mode() != runtime.READER:
            return Response({"ok": True})
        dbswitch.exit_reader()
        end_session(request)
        return Response({"ok": True})
