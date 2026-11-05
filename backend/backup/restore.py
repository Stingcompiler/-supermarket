"""قراءة `.rafbackup` واستعادته.

- `inspect`: manifest فقط (لعرض التاريخ وآخر تسلسل قبل طلب العبارة).
- `extract`: فك في مجلد مرحلي مع منع zip-slip والروابط وأي عضو غير متوقع، ثم فحص السلامة.
- `restore_to`: يضع store.db وsettings.json وmedia/ في مجلد بيانات هدف.
- `restore_live`: مالك فقط عملياً (2ب تفرض ذلك): نسخة أمان → إيقاف الكتابة → تبديل → RestoreEvent.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import zipfile
import zlib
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
from .snapshot import check_integrity, read_last_sequence, snapshot_database

MAX_DECOMPRESSED = 4 * 1024**3
SPACE_MARGIN = 64 * 1024**2
disk_usage = shutil.disk_usage  # يُستبدل في الاختبارات
ALLOWED_TOP = ("store.db", "settings.json")
MEDIA_PREFIX = "media/"


@dataclass
class Extracted:
    manifest: Manifest
    staging: Path
    db_path: Path
    settings_path: Path | None
    media_dir: Path | None


# ما يرفعه zipfile عند تلف بنية الأرشيف (تلف الفلاشة الواقعي): CRC، علامة تشفير، طريقة ضغط غير
# مدعومة، deflate معطوب، نهاية مبتورة. كلها «ملف تالف» لا 500 (5-S4).
_ZIP_ERRORS = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    RuntimeError,
    NotImplementedError,
    zlib.error,
    EOFError,
    OSError,
    ValueError,
)


def _open_zip(archive: Path) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(archive)
    except _ZIP_ERRORS as exc:  # ValueError: NUL في المسار
        raise CorruptArchiveError("الملف ليس نسخة رفّ صالحة") from exc
    try:
        names = sorted(zf.namelist())
        if names != ["manifest.json", "payload.bin"]:
            raise CorruptArchiveError("محتوى الأرشيف غير متوقع")
        for name in names:
            info = zf.getinfo(name)
            if info.flag_bits & 0x1 or info.compress_type not in (
                zipfile.ZIP_STORED,
                zipfile.ZIP_DEFLATED,
            ):
                raise CorruptArchiveError("بنية الأرشيف تالفة")
    except BaseException:
        zf.close()
        raise
    return zf


def _read_member(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        return zf.read(name)
    except _ZIP_ERRORS as exc:
        raise CorruptArchiveError("الملف تالف؛ تعذرت قراءته") from exc


def inspect(archive: Path) -> Manifest:
    with _open_zip(archive) as zf:
        manifest = Manifest.from_json(_read_member(zf, "manifest.json"))
        info = zf.getinfo("payload.bin")
        if info.file_size != manifest.payload_size:
            raise CorruptArchiveError("حجم الحمولة لا يطابق manifest")
    return manifest


def key_from_phrase(manifest: Manifest, phrase: str) -> bytes:
    return crypto.derive_key(phrase, bytes.fromhex(manifest.kdf["salt"]), manifest.kdf)


def required_space(manifest: Manifest) -> int:
    """الحمولة المشفّرة في الذاكرة + الملفات المفكوكة في المرحلي + نسختها عند التبديل + هامش."""
    return (
        manifest.payload_size
        + 2 * sum(int(f.get("size", 0)) for f in manifest.files)
        + SPACE_MARGIN
    )


def check_space(target_dir: Path, manifest: Manifest) -> None:
    target_dir = Path(target_dir)
    probe = target_dir if target_dir.exists() else target_dir.parent
    free = disk_usage(probe).free
    need = required_space(manifest)
    if free < need:
        raise BackupError(
            f"المساحة الحرة غير كافية للاستعادة: متاح {free // 1024**2} م.ب، "
            f"مطلوب نحو {need // 1024**2} م.ب"
        )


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
        ciphertext = _read_member(zf, "payload.bin")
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
    try:
        return _extract_members(plain, manifest, staging)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)  # لا يبقى فك جزئي لأرشيف مرفوض
        raise


def _extract_members(plain: bytes, manifest: Manifest, staging: Path) -> Extracted:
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
    if read_last_sequence(db_path) != manifest.last_sequence:
        raise CorruptArchiveError("آخر تسلسل في القاعدة لا يطابق manifest؛ النسخة غير متسقة")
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
    manifest = inspect(archive)
    _check_schema(manifest)
    check_space(target_dir, manifest)
    ex = extract(archive, key, staging)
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


IN_PROGRESS = ".restore-in-progress.json"


def _no_copy(src, dst, *args, **kwargs):
    """بديل النسخ في `shutil.move`: إعادة التسمية أو لا شيء."""
    raise OSError(f"إعادة التسمية تعذّرت ولا نسخ أثناء الاستعادة: {src}")


def _move_aside(src: Path, aside_dir: Path, name: str) -> Path | None:
    """ينحّي ملفاً/مجلداً إلى المجلد الجانبي بإعادة التسمية وحدها (ذرّية، نفس القرص) ليُرجَع عند الفشل.

    `shutil.move` وحده يلجأ، حين تتعذّر إعادة التسمية (Windows، ملف مفتوح داخل media/)، إلى النسخ
    ثم الحذف ويتوقف في منتصفه فتبقى نسخة ناقصة (5-R1)؛ هنا يُمنع النسخ فيفشل قبل أي مساس بالأصل.
    """
    if not src.exists():
        return None
    dest = aside_dir / name
    try:
        shutil.move(str(src), str(dest), copy_function=_no_copy)
    except shutil.Error as exc:
        # copytree يجمع رفض كل ملف في قائمة واحدة بمساراتها كاملة (23 ك.ب لأربعين ملفاً)؛
        # للمالك سبب واحد قصير. ما أنشأه copytree من مجلدات فارغة في الجانبي يُزال مع الرجوع.
        raise OSError(
            f"تعذّرت إعادة تسمية {name} إلى المجلد الجانبي (ملف مفتوح أو قيد الاستعمال؟)؛ "
            "لا نسخ أثناء الاستعادة"
        ) from exc
    return dest


ASIDE_NAME = re.compile(r"^\.restore-previous-\d{8}-\d{6}$")
_RECOVER_ITEMS = (
    ("store.db", "store.db"),
    ("store.db-wal", "store.db-wal"),
    ("store.db-shm", "store.db-shm"),
    ("settings.json", "settings.json"),
    ("media", "media"),
)


def _read_marker(marker: Path) -> tuple[Path | None, str]:
    """(المجلد الجانبي إن كان اسمه بالصيغة المتوقعة، المرحلة). لا يُقبل اسم من خارج الصيغة (5-S3)."""
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        name = data["aside"]
        stage = data.get("stage", "aside")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None, "aside"
    if not isinstance(name, str) or not ASIDE_NAME.match(name):
        return None, "aside"
    return marker.parent / name, stage if isinstance(stage, str) else "aside"


def _restore_item(src: Path, dst: Path, overwrite: bool) -> bool:
    """يعيد عنصراً من الجانبي. إن كانت الوجهة موجودة: مجلد فارغ يُزال؛ غيره يُستبدل فقط إن
    `overwrite` (المرحلة بعد الوضع: ما في مكانه من النسخة الجديدة)، وإلا يُتخطّى (5-S1)."""
    if not src.exists():
        return True
    if dst.exists():
        if dst.is_dir() and not any(dst.iterdir()):
            dst.rmdir()  # أُعيد إنشاؤه فارغاً أثناء النافذة (paths.media_dir())
        elif overwrite:
            shutil.rmtree(dst) if dst.is_dir() else dst.unlink()
        else:
            return False
    os.rename(src, dst)
    return True


def recover_interrupted() -> str:
    """عند التشغيل: إن قُتلت العملية أثناء التبديل، تُعاد الحالة السابقة من المجلد الجانبي.

    يعيد "clean" (لا أثر)، أو "rolled_back" (أُعيدت القاعدة وملفاتها كاملة)، أو
    "rolled_back_partial" (أُعيدت القاعدة وتُخطّي ما وجهته موجودة؛ المجلد الجانبي يُبقى ولا يُحذف
    منه شيء، 5-S1)، أو "kept_side_folder" (القاعدة في مكانها بعلامة بلا مرحلة؛ لا يُلمس شيء).
    العلامة بمرحلة "placing" تعني أن القاعدة الجديدة وُضعت أو كانت توضع: الاستعادة لم تكتمل
    فتعود الحالة السابقة كاملة ويعيد المالك الاستعادة (5-S5).
    يرفع BackupError ويُبقي العلامة إن غابت القاعدة ولا جانبي يُعيدها (5-S2): لا تشغيل على فراغ.
    """
    data_dir = paths.data_dir()
    marker = data_dir / IN_PROGRESS
    if not marker.is_file():
        return "clean"
    aside, stage = _read_marker(marker)
    live_db = paths.db_path()
    shutil.rmtree(data_dir / ".restore-staging", ignore_errors=True)
    recoverable = aside is not None and aside.is_dir() and (aside / "store.db").is_file()
    if recoverable and (stage == "placing" or not live_db.exists()):
        placed = stage == "placing"
        if placed:  # ما في مكانه من النسخة الجديدة يُزال مع سجلها قبل إعادة السابقة
            for p in (Path(str(live_db) + "-wal"), Path(str(live_db) + "-shm"), live_db):
                p.unlink(missing_ok=True)
        skipped = [
            name
            for name, dst_name in _RECOVER_ITEMS
            if not _restore_item(aside / name, data_dir / dst_name, overwrite=placed)
        ]
        if not live_db.exists():
            raise BackupError(
                "تعذّر استرداد قاعدة البيانات من استعادة مقطوعة؛ لا تستعمل التطبيق. "
                f"الحالة السابقة في: {aside}"
            )
        if skipped:
            marker.unlink(missing_ok=True)
            return "rolled_back_partial"
        shutil.rmtree(aside, ignore_errors=True)
        marker.unlink(missing_ok=True)
        return "rolled_back"
    if not live_db.exists():
        raise BackupError(
            "قاعدة البيانات غائبة بعد استعادة مقطوعة ولا أثر يُعيدها؛ لا تستعمل التطبيق. "
            f"استعد آخر نسخة أمان من: {paths.backups_dir()}"
        )
    marker.unlink(missing_ok=True)
    return "kept_side_folder" if aside is not None and aside.exists() else "clean"


def restore_live(archive: Path, key: bytes, performed_by=None):
    """يستبدل قاعدة التشغيل بعد نسخة أمان، بتبديل منضبط يُرجَع عنه بالكامل عند أي فشل.

    الترتيب (أمر العمل 7.3): فحص الحزمة والإصدار والمساحة → فك مرحلي مع كل الفحوص (قبل أي
    مساس بالحي) → إيقاف الكتابة وإغلاق الاتصالات → نسخة أمان مُتحقَّق منها → تنحية الحالة
    الحالية جانباً (إعادة تسمية) → وضع الجديدة → RestoreEvent. أي فشل بعد إيقاف الكتابة يُعيد
    القاعدة والإعدادات والوسائط السابقة ويستأنف الكتابة. بعد النجاح يجب إعادة التشغيل (run_id جديد).
    """
    from django.db import connections

    from .models import RestoreEvent

    data_dir = paths.data_dir()
    manifest = inspect(archive)
    _check_schema(manifest)
    check_space(data_dir, manifest)
    staging = data_dir / ".restore-staging"
    ex = extract(archive, key, staging)  # يفشل هنا قبل أي مساس بالقاعدة الحية

    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    safety = paths.backups_dir() / f"safety-before-restore-{stamp}.db"
    aside = data_dir / f".restore-previous-{stamp}"
    previous_run = runtime.RUN_ID
    live_db = paths.db_path()
    wal_shm = (Path(str(live_db) + "-wal"), Path(str(live_db) + "-shm"))

    runtime.stop_accepting_writes()
    connections.close_all()
    try:
        if live_db.exists():
            snapshot_database(live_db, safety)  # تفحص سلامة نسخة الأمان قبل المتابعة
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        runtime.resume_writes()
        raise BackupError(f"تعذّر أخذ نسخة أمان من الحالة الحالية؛ لم تُمس القاعدة: {exc}") from exc

    media_target = data_dir / "media"  # دون إنشاء تلقائي؛ paths.media_dir() ينشئ المجلد
    moved: dict[str, Path | None] = {}  # المفتاح موجود = نُحّي بنجاح (القيمة None = لم يكن موجوداً)
    placed = False  # القاعدة الجديدة وُضعت في مكان الحية
    try:
        aside.mkdir(parents=True, exist_ok=True)
        # علامة «استعادة جارية»: لو قُتلت العملية بين التنحية والوضع أعاد التشغيل التالي المنحّاة
        (data_dir / IN_PROGRESS).write_text(
            json.dumps({"aside": aside.name, "started": stamp}), encoding="utf-8"
        )
        # القاعدة السابقة تُنحّى مع ملفي WAL وSHM لا يُحذفان: قد يحويان التزامات لم تُنقل بعد
        # (اتصال في خيط آخر)، ويعودون معاً عند الرجوع. الجديدة لا تجد سجلاً قديماً يُطبَّق عليها.
        moved["db"] = _move_aside(live_db, aside, "store.db")
        moved["wal"] = _move_aside(wal_shm[0], aside, "store.db-wal")
        moved["shm"] = _move_aside(wal_shm[1], aside, "store.db-shm")
        moved["settings"] = _move_aside(data_dir / "settings.json", aside, "settings.json")
        moved["media"] = _move_aside(media_target, aside, "media")
        # المرحلة «الوضع» في العلامة قبل وضع القاعدة: قتل من هنا حتى اكتمال التنظيف يُرجَع عنه
        # كاملاً عند التشغيل التالي (ما وُضع من النسخة الجديدة يُزال وتعود السابقة) (5-S5)
        (data_dir / IN_PROGRESS).write_text(
            json.dumps({"aside": aside.name, "started": stamp, "stage": "placing"}),
            encoding="utf-8",
        )
        os.replace(ex.db_path, live_db)
        placed = True
        if ex.settings_path:
            os.replace(ex.settings_path, data_dir / "settings.json")
        if ex.media_dir:
            if media_target.is_dir():
                # أُعيد إنشاؤه فارغاً أثناء النافذة (paths.media_dir() من طلب للشعار)؛ لولا
                # إزالته لانتقلت الوسائط الجديدة إلى media/media/
                media_target.rmdir()  # غير فارغ → OSError → رجوع كامل
            shutil.move(str(ex.media_dir), str(media_target), copy_function=_no_copy)
    except Exception as exc:
        # رجوع كامل، خطوة خطوة ولا تُسقط خطوةٌ فاشلة ما بعدها (5-N1): لا يُمس إلا ما تحرّك فعلاً.
        # ما لم يُنحَّ (فشلت تنحيته أو لم نصل إليه) هو الأصل في مكانه، وWAL/SHM الحية معه.
        problems: list[str] = []

        def step(fn) -> None:
            try:
                fn()
            except Exception as err:  # noqa: BLE001
                problems.append(str(err))

        if placed:  # الجديدة وُضعت: تُزال مع أي سجل WAL/SHM أنشأته
            for leftover in wal_shm:
                step(lambda p=leftover: p.unlink(missing_ok=True))
            step(lambda: live_db.unlink(missing_ok=True))
        for name, src in (("media", media_target), ("settings", data_dir / "settings.json")):
            if name not in moved:
                continue
            if src.is_dir():
                step(lambda s=src: shutil.rmtree(s))
            elif src.exists():
                step(lambda s=src: s.unlink())
            if moved[name]:
                step(
                    lambda n=name, s=src: shutil.move(str(moved[n]), str(s), copy_function=_no_copy)
                )
        for name, dst in (("db", live_db), ("wal", wal_shm[0]), ("shm", wal_shm[1])):
            if moved.get(name):
                step(
                    lambda n=name, d=dst: shutil.move(str(moved[n]), str(d), copy_function=_no_copy)
                )
        if not live_db.exists() and safety.exists():
            step(lambda: shutil.copyfile(safety, live_db))
        shutil.rmtree(staging, ignore_errors=True)
        if not problems:
            shutil.rmtree(aside, ignore_errors=True)  # وإلا يُبقى: قد يحوي ما تعذّرت إعادته
        if live_db.exists():
            (data_dir / IN_PROGRESS).unlink(missing_ok=True)
            runtime.resume_writes()
        if problems:
            raise BackupError(
                f"فشلت الاستعادة وأُعيدت الحالة السابقة: {exc}؛ "
                f"تعذّر جزء من الرجوع وأُبقي المجلد الجانبي: {'; '.join(problems)}"
            ) from exc
        raise BackupError(f"فشلت الاستعادة وأُعيدت الحالة السابقة: {exc}") from exc
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(aside, ignore_errors=True)
    (data_dir / IN_PROGRESS).unlink(missing_ok=True)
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
