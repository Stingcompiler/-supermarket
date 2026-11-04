"""إنشاء `.rafbackup`: لقطة → فحص → حمولة (tar) → zstd → AES-GCM → كتابة مؤقتة → تحقق → نقل.

الحمولة تُعالج دفعة واحدة في الذاكرة (قيد موثّق في KNOWN_LIMITS؛ قواعد المتاجر صغيرة).
"""

from __future__ import annotations

import errno
import hashlib
import io
import os
import tarfile
import tempfile
import uuid
import zipfile
from pathlib import Path

import zstandard
from django.utils import timezone

from backend.core import runtime
from backend.core.version import SCHEMA_VERSION, app_version
from backend.platform import paths

from . import crypto
from .errors import BackupError
from .manifest import CIPHER, COMPRESSION, Manifest
from .models import BackupArtifact, BackupJob, JobStatus
from .snapshot import read_last_sequence, snapshot_database

MAX_PAYLOAD_BYTES = 2 * 1024**3
EXTENSION = ".rafbackup"


_OS_MESSAGES = {
    errno.ENOSPC: "لا مساحة كافية على الوجهة",
    errno.ENXIO: "انقطع الاتصال بالوسيط أثناء الكتابة (فُصلت الفلاشة؟)",
    errno.ENODEV: "انقطع الاتصال بالوسيط أثناء الكتابة (فُصلت الفلاشة؟)",
    errno.EIO: "خطأ قراءة/كتابة على الوسيط",
    errno.ENOENT: "مجلد الوجهة لم يعد موجوداً (فُصلت الفلاشة؟)",
    errno.EROFS: "الوسيط للقراءة فقط",
    errno.EACCES: "لا صلاحية للكتابة على الوجهة",
    errno.EPERM: "لا صلاحية للكتابة على الوجهة",
}


def describe_os_error(exc: OSError) -> str:
    """سبب واضح بالعربية مع نص النظام الأصلي بين قوسين (للسجل ولمطابقة الرسائل)."""
    known = _OS_MESSAGES.get(exc.errno or 0)
    raw = exc.strerror or str(exc)
    return f"{known} ({raw})" if known else f"خطأ في الوجهة: {raw}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _add_file(tar: tarfile.TarFile, path: Path, arcname: str, files: list[dict]) -> None:
    info = tar.gettarinfo(str(path), arcname=arcname)
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    with open(path, "rb") as fh:
        data = fh.read()
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))
    files.append({"path": arcname, "size": len(data), "sha256": _sha256(data)})


def build_payload(db_snapshot: Path, settings_path: Path | None, media_dir: Path | None):
    """tar غير مضغوط في الذاكرة: store.db + settings.json + media/**. يعيد (bytes, files)."""
    buf = io.BytesIO()
    files: list[dict] = []
    with tarfile.open(fileobj=buf, mode="w") as tar:
        _add_file(tar, db_snapshot, "store.db", files)
        if settings_path and settings_path.is_file():
            _add_file(tar, settings_path, "settings.json", files)
        if media_dir and media_dir.is_dir():
            for p in sorted(media_dir.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    _add_file(tar, p, f"media/{p.relative_to(media_dir).as_posix()}", files)
    data = buf.getvalue()
    if len(data) > MAX_PAYLOAD_BYTES:
        raise BackupError("حجم البيانات يتجاوز الحد المدعوم للنسخة الواحدة")
    return data, files


def _write_archive(target: Path, manifest: Manifest, payload: bytes) -> None:
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", manifest.to_json())
        zf.writestr("payload.bin", payload)
    with open(target, "rb+") as fh:
        os.fsync(fh.fileno())


def _verify_written(target: Path, expected_sha: str) -> None:
    with zipfile.ZipFile(target) as zf:
        if sorted(zf.namelist()) != ["manifest.json", "payload.bin"]:
            raise BackupError("الملف المكتوب ناقص")
        if _sha256(zf.read("payload.bin")) != expected_sha:
            raise BackupError("بصمة الحمولة بعد الكتابة لا تطابق")


def _finalize(tmp: Path, final: Path) -> None:
    os.replace(tmp, final)
    # مزامنة المجلد تحسين لا شرط: الملف نفسه مُزامَن في _write_archive. على Windows لا يُفتح
    # المجلد أصلاً (PermissionError) ولا يجوز أن يُفشل ذلك نسخة كُتبت واكتملت.
    try:
        dir_fd = os.open(str(final.parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass  # بعض الأنظمة لا تدعم fsync على مجلد
    finally:
        os.close(dir_fd)


def create_backup(
    dest_dir: Path,
    key: bytes,
    *,
    store,
    trigger: str,
    actor=None,
    volume_id: str = "",
    db_path: Path | None = None,
    settings_path: Path | None = None,
    media_dir: Path | None = None,
    now=None,
) -> BackupArtifact:
    """ينشئ نسخة ويسجّل النتيجة الحقيقية في BackupJob. يرفع BackupError عند أي فشل."""
    now = now or timezone.now()
    dest_dir = Path(dest_dir)
    job = BackupJob.objects.create(
        trigger=trigger,
        destination_dir=str(dest_dir),
        destination_volume_id=volume_id,
        started_by=actor,
    )
    backup_id = uuid.uuid4()
    tmp_target = None
    try:
        if len(key) != crypto.KEY_BYTES:
            raise BackupError("مفتاح النسخ غير صالح")
        dest_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="raf-backup-") as work:
            snap = Path(work) / "store.db"
            snapshot_database(db_path or paths.db_path(), snap)
            last_sequence = read_last_sequence(snap)
            plain, files = build_payload(
                snap,
                settings_path if settings_path is not None else paths.data_dir() / "settings.json",
                media_dir if media_dir is not None else paths.media_dir(),
            )
        compressed = zstandard.ZstdCompressor(level=6).compress(plain)
        manifest = Manifest(
            store_id=str(store.id),
            store_name=store.name,
            backup_id=str(backup_id),
            created_at=now.isoformat(),
            app_version=app_version(),
            schema_version=SCHEMA_VERSION,
            last_sequence=last_sequence,
            run_id=runtime.RUN_ID,
            kdf={**crypto.KDF_PARAMS, "salt": bytes(store.kdf_salt).hex()},
            cipher=CIPHER,
            nonce="",
            payload_sha256="",
            payload_size=0,
            compression=COMPRESSION,
            files=files,
        )
        nonce, ciphertext = crypto.encrypt(key, compressed, manifest.aad())
        manifest.nonce = nonce.hex()
        manifest.payload_sha256 = _sha256(ciphertext)
        manifest.payload_size = len(ciphertext)

        stamp = now.strftime("%Y%m%d-%H%M%S")
        final = dest_dir / f"raf-{stamp}-{str(backup_id)[:8]}{EXTENSION}"
        tmp_target = dest_dir / f".{final.name}.part"
        _write_archive(tmp_target, manifest, ciphertext)
        _verify_written(tmp_target, manifest.payload_sha256)
        _finalize(tmp_target, final)
        tmp_target = None

        artifact = BackupArtifact.objects.create(
            job=job,
            backup_id=backup_id,
            path=str(final),
            size_bytes=final.stat().st_size,
            sha256=manifest.payload_sha256,
            last_sequence=last_sequence,
            schema_version=SCHEMA_VERSION,
            app_version=manifest.app_version,
            created_at=now,
        )
        job.status = JobStatus.SUCCEEDED
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "finished_at"])
        return artifact
    except Exception as exc:
        job.status = JobStatus.FAILED
        job.error = (
            describe_os_error(exc)
            if isinstance(exc, OSError) and not isinstance(exc, BackupError)
            else str(exc)
        )[:500]
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error", "finished_at"])
        if tmp_target is not None:
            try:
                Path(tmp_target).unlink(missing_ok=True)
            except OSError:
                pass  # الوسيط نفسه اختفى؛ لا ملف جزئي يمكن تركه
        if isinstance(exc, BackupError):
            raise
        if isinstance(exc, OSError):
            raise BackupError(f"فشل إنشاء النسخة: {describe_os_error(exc)}") from exc
        raise BackupError(f"فشل إنشاء النسخة: {exc}") from exc
