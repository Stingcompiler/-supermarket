"""قراءة `.rafbackup` واستعادته.

- `inspect`: manifest فقط (لعرض التاريخ وآخر تسلسل قبل طلب العبارة).
- `extract`: فك في مجلد مرحلي مع منع zip-slip والروابط وأي عضو غير متوقع، ثم فحص السلامة.
- `restore_to`: يضع store.db وsettings.json وmedia/ في مجلد بيانات هدف.
- `restore_live`: مالك فقط عملياً (2ب تفرض ذلك): نسخة أمان → إيقاف الكتابة → تبديل → RestoreEvent.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import zstandard
from django.utils import timezone

from backend.core import runtime
from backend.core.version import SCHEMA_VERSION
from backend.platform import paths

from . import crypto
from .errors import BackupError, CorruptArchiveError
from .manifest import Manifest
from .snapshot import check_integrity, snapshot_database

MAX_DECOMPRESSED = 4 * 1024**3
ALLOWED_TOP = ("store.db", "settings.json")
MEDIA_PREFIX = "media/"


@dataclass
class Extracted:
    manifest: Manifest
    staging: Path
    db_path: Path
    settings_path: Path | None
    media_dir: Path | None


def _open_zip(archive: Path) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError) as exc:
        raise CorruptArchiveError("الملف ليس نسخة رفّ صالحة") from exc
    names = sorted(zf.namelist())
    if names != ["manifest.json", "payload.bin"]:
        zf.close()
        raise CorruptArchiveError("محتوى الأرشيف غير متوقع")
    return zf


def inspect(archive: Path) -> Manifest:
    with _open_zip(archive) as zf:
        manifest = Manifest.from_json(zf.read("manifest.json"))
        info = zf.getinfo("payload.bin")
        if info.file_size != manifest.payload_size:
            raise CorruptArchiveError("حجم الحمولة لا يطابق manifest")
    return manifest


def key_from_phrase(manifest: Manifest, phrase: str) -> bytes:
    return crypto.derive_key(phrase, bytes.fromhex(manifest.kdf["salt"]), manifest.kdf)


def _safe_member(member: tarfile.TarInfo) -> str:
    name = member.name
    pure = PurePosixPath(name)
    if (
        pure.is_absolute()
        or ".." in pure.parts
        or name.startswith("/")
        or "\\" in name
        or any(p in ("", ".") for p in pure.parts)
    ):
        raise CorruptArchiveError(f"مسار غير آمن داخل النسخة: {name}")
    if not (member.isfile() or member.isdir()):
        raise CorruptArchiveError(f"عضو غير مسموح (رابط/جهاز): {name}")
    if member.isdir():
        if not (name == "media" or name.startswith(MEDIA_PREFIX)):
            raise CorruptArchiveError(f"مجلد غير متوقع: {name}")
        return name
    if name not in ALLOWED_TOP and not name.startswith(MEDIA_PREFIX):
        raise CorruptArchiveError(f"ملف غير متوقع داخل النسخة: {name}")
    return name


def extract(archive: Path, key: bytes, staging: Path) -> Extracted:
    manifest = inspect(archive)
    with _open_zip(archive) as zf:
        ciphertext = zf.read("payload.bin")
    if hashlib.sha256(ciphertext).hexdigest() != manifest.payload_sha256:
        raise CorruptArchiveError("بصمة الحمولة لا تطابق؛ الملف تالف")
    compressed = crypto.decrypt(key, bytes.fromhex(manifest.nonce), ciphertext, manifest.aad())
    try:
        plain = zstandard.ZstdDecompressor().decompress(
            compressed, max_output_size=MAX_DECOMPRESSED
        )
    except zstandard.ZstdError as exc:
        raise CorruptArchiveError("تعذر فك الضغط") from exc

    staging = Path(staging)
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    expected = {f["path"]: f for f in manifest.files}
    seen: set[str] = set()
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:") as tar:
            for member in tar:
                name = _safe_member(member)
                target = staging / name
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if name not in expected:
                    raise CorruptArchiveError(f"ملف غير مذكور في manifest: {name}")
                src = tar.extractfile(member)
                data = src.read() if src else b""
                if hashlib.sha256(data).hexdigest() != expected[name]["sha256"]:
                    raise CorruptArchiveError(f"بصمة الملف لا تطابق: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                seen.add(name)
    except tarfile.TarError as exc:
        raise CorruptArchiveError("حمولة النسخة تالفة") from exc
    missing = set(expected) - seen
    if missing or "store.db" not in seen:
        raise CorruptArchiveError(f"ملفات ناقصة في النسخة: {sorted(missing) or ['store.db']}")
    db_path = staging / "store.db"
    check_integrity(db_path)
    settings_path = staging / "settings.json"
    media_dir = staging / "media"
    return Extracted(
        manifest=manifest,
        staging=staging,
        db_path=db_path,
        settings_path=settings_path if settings_path.is_file() else None,
        media_dir=media_dir if media_dir.is_dir() else None,
    )


def _check_schema(manifest: Manifest) -> None:
    if manifest.schema_version > SCHEMA_VERSION:
        raise BackupError(
            f"النسخة من إصدار أحدث (مخطط {manifest.schema_version} > {SCHEMA_VERSION})؛ "
            "حدّث التطبيق أولاً"
        )


def restore_to(
    archive: Path, key: bytes, target_dir: Path, staging: Path | None = None
) -> Manifest:
    """يستعيد النسخة إلى مجلد بيانات هدف (يُنشأ إن لزم). لا يلمس القاعدة الحية."""
    target_dir = Path(target_dir)
    staging = Path(staging) if staging else target_dir / ".restore-staging"
    ex = extract(archive, key, staging)
    _check_schema(ex.manifest)
    target_dir.mkdir(parents=True, exist_ok=True)
    db = target_dir / "store.db"
    for leftover in (Path(str(db) + "-wal"), Path(str(db) + "-shm")):
        leftover.unlink(missing_ok=True)
    os.replace(ex.db_path, db)
    if ex.settings_path:
        os.replace(ex.settings_path, target_dir / "settings.json")
    if ex.media_dir:
        media = target_dir / "media"
        if media.exists():
            shutil.rmtree(media)
        shutil.move(str(ex.media_dir), str(media))
    shutil.rmtree(staging, ignore_errors=True)
    return ex.manifest


def restore_live(archive: Path, key: bytes, performed_by=None):
    """يستبدل قاعدة التشغيل بعد نسخة أمان. بعدها يجب إعادة تشغيل التطبيق (run_id جديد)."""
    from django.db import connections

    from .models import RestoreEvent

    data_dir = paths.data_dir()
    manifest = inspect(archive)
    _check_schema(manifest)
    staging = data_dir / ".restore-staging"
    ex = extract(archive, key, staging)  # يفشل هنا قبل أي مساس بالقاعدة الحية

    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    safety = paths.backups_dir() / f"safety-before-restore-{stamp}.db"
    previous_run = runtime.RUN_ID
    runtime.stop_accepting_writes()
    connections.close_all()
    live_db = paths.db_path()
    try:
        if live_db.exists():
            snapshot_database(live_db, safety)
        os.replace(ex.db_path, live_db)
        for leftover in (Path(str(live_db) + "-wal"), Path(str(live_db) + "-shm")):
            leftover.unlink(missing_ok=True)
        if ex.settings_path:
            os.replace(ex.settings_path, data_dir / "settings.json")
        if ex.media_dir:
            media = paths.media_dir()
            shutil.rmtree(media, ignore_errors=True)
            shutil.move(str(ex.media_dir), str(media))
    except Exception as exc:
        if safety.exists():
            shutil.copyfile(safety, live_db)  # رجوع إلى الحالة السابقة
        shutil.rmtree(staging, ignore_errors=True)
        runtime.resume_writes()
        raise BackupError(f"فشلت الاستعادة وأُعيدت القاعدة السابقة: {exc}") from exc
    shutil.rmtree(staging, ignore_errors=True)
    connections.close_all()
    event = RestoreEvent.objects.create(
        backup_id=manifest.backup_id,
        source_path=str(archive),
        performed_by=performed_by,
        previous_run_id=previous_run,
        safety_copy_path=str(safety) if safety.exists() else "",
        result="restored",
        detail=f"last_sequence={manifest.last_sequence}; requires_restart",
    )
    return event
