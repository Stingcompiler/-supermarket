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
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import threading
import time
import uuid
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
    try:
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
    except OSError as exc:
        raise BackupError(f"تعذّر تهيئة المجلد المرحلي للاستعادة: {exc.strerror or exc}") from exc
    try:
        return _extract_members(plain, manifest, staging)
    except OSError as exc:  # القرص امتلأ أو انقطع أثناء الفك (5-T8): خطأ واضح لا 500
        shutil.rmtree(staging, ignore_errors=True)
        raise BackupError(
            f"تعذّر فك النسخة إلى المجلد المرحلي: {exc.strerror or exc}؛ لم تُمس القاعدة"
        ) from exc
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
                _fsync_path(target)  # ما يُوضع في مكانه لاحقاً يجب أن يكون على القرص فعلاً (5-Z5)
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


INFLIGHT_WAIT_S = 10.0  # انتظار الطلبات الجارية بعد إغلاق النافذة وقبل لقطة الأمان (5-W5، 5-X1)
_RESTORE_LOCK = threading.Lock()  # استعادة واحدة في العملية (5-X4)
IN_PROGRESS = ".restore-in-progress.json"
TMP_DIR = ".restore-tmp"  # ملف العلامة المؤقت قبل استبداله ذرّياً (5-Y1)
MARKER_COPY = ".restore-marker-copy.json"  # نسخة العلامة داخل الجانبي: تحكي إن تلفت الأصلية (5-Z4)
RESTORING_SUFFIX = ".restoring"  # القاعدة المُعادة من نسخة الأمان قبل استبدالها ذرّياً (5-Z1)
STAGE_ASIDE, STAGE_PLACING, STAGE_DONE = "aside", "placing", "done"
ASIDE_NAME = re.compile(r"^\.restore-previous-\d{8}-\d{6}$")
# ترتيب الإرجاع من المجلد الجانبي: القاعدة آخراً، فما دامت غائبة فالاسترداد لم يكتمل ويُستأنف
# في التشغيل التالي ما دامت العلامة (5-T3)
RECOVER_ORDER = ("settings.json", "media", "store.db-shm", "store.db-wal", "store.db")
log = logging.getLogger(__name__)


def _last_sequence(db: Path) -> int | None:
    """آخر تسلسل كما تراه القاعدة، أو None إن تعذّرت القراءة أو غاب جدول التسلسل: لا يرفع ولا
    يعيد صفراً مضلّلاً (5-W4، 5-X3)."""
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='core_sequence'"
            ).fetchone()
        finally:
            conn.close()
        if not has_table:
            return None  # ملف معطوب أو قاعدة بلا جدول التسلسل: لا صفر مضلّل
        return read_last_sequence(db)
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return None


def _wait_for_inflight_requests() -> bool:
    """النافذة مغلقة الآن (حقبة جديدة)؛ ما اجتاز البوابة قبلها من طلبات (كتابةً أو قراءةً) ينتهي
    أولاً: كتابة بعد لقطة الأمان تضيع من الجديدة ومن النسخة (5-W5)، وقراءة تفتح اتصالاً أثناء التبديل
    تمسك فهرس السجل أو تحذفه حين تُغلق (5-X1). ما يصل بعد الإغلاق يُرفض في البوابة فلا يُنتظر
    (N-030). يعيد False إن لم تنتهِ في المهلة."""
    deadline = time.monotonic() + INFLIGHT_WAIT_S
    while runtime.stale_requests_elsewhere() > 0:  # ما بدأ بعد إغلاق النافذة يُرفض ولا يُنتظر (N-030)
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _no_copy(src, dst, *args, **kwargs):
    """بديل النسخ في `shutil.move`: إعادة التسمية أو لا شيء."""
    raise OSError(f"إعادة التسمية تعذّرت ولا نسخ أثناء الاستعادة: {src}")


def _rename_only(src: Path, dst: Path, label: str) -> None:
    """نقل بإعادة التسمية وحدها (ذرّية، نفس القرص)؛ لا نسخ ثم حذف يتوقف في منتصفه (5-R1).

    `shutil.move` يبقى (الاختبارات تحقن فشله)، وحين تتعذّر إعادة التسمية يجمع `copytree` رفض
    كل ملف في رسالة بمساراتها كاملة (23 ك.ب لأربعين ملفاً)؛ للمالك سبب واحد قصير (5-S5، 5-T6).
    وجهة موجودة ترفض قبل النقل: `shutil.move` إلى مجلد موجود ينقل داخله (`media/media/`) — يحدث
    حين يفشل حذف ما في مكان الوسائط أثناء الرجوع ثم تُعاد القديمة (التقطته المصفوفة، N-022).
    """
    if dst.exists():
        raise OSError(f"تعذّرت إعادة تسمية {label}: الوجهة موجودة ولم تُزَل")
    try:
        shutil.move(str(src), str(dst), copy_function=_no_copy)
    except (shutil.Error, OSError) as exc:
        # لمجلد: يكون `copytree` قد أنشأ هيكل الوجهة فارغاً قبل أن يرفض النسخ؛ لو بقي لعدّه الاسترداد
        # نسخة الوسائط القديمة فاستبدل به الحقيقية (التقطته المصفوفة، N-024)
        try:
            if dst.is_dir() and not any(p.is_file() for p in dst.rglob("*")):
                shutil.rmtree(dst, ignore_errors=True)
        except OSError:
            pass
        if isinstance(exc, shutil.Error):
            raise OSError(
                f"تعذّرت إعادة تسمية {label} (ملف مفتوح أو قيد الاستعمال؟)؛ لا نسخ أثناء الاستعادة"
            ) from exc
        raise


def _move_aside(src: Path, aside_dir: Path, name: str) -> Path | None:
    """ينحّي ملفاً/مجلداً إلى المجلد الجانبي ليُرجَع عند الفشل. None = لم يكن موجوداً."""
    if not src.exists():
        return None
    dest = aside_dir / name
    _rename_only(src, dest, f"{name} إلى المجلد الجانبي")
    return dest


def _write_marker(
    data_dir: Path,
    aside_name: str,
    stamp: str,
    stage: str,
    had: list,
    event: dict | None = None,
    seq: int | None = None,
    safety: Path | None = None,
) -> None:
    """`had`: ما كان للحالة السابقة من العناصر قبل التنحية؛ به يُعرف عند الاسترداد ما أُعيد
    فعلاً (غاب من الجانبي وموجود في مكانه) مما وُضع من النسخة الجديدة ولا مقابل له (5-T4).
    `event`: بيانات `RestoreEvent` مع مرحلة «تم»، فإن قُتلت العملية قبل تسجيله سجّله التشغيل
    التالي (5-U2)."""
    data = {"aside": aside_name, "started": stamp, "stage": stage, "had": had}
    if event is not None:
        data["event"] = event
    if seq is not None:  # آخر تسلسل قبل التبديل ونسخة الأمان: الاسترداد يتحقق أن ما أُعيد يحمله
        data["seq"] = seq  # (5-X1)
    if safety is not None:
        data["safety"] = str(safety)
    text = json.dumps(data)
    # نسخة داخل الجانبي أولاً: إن تلفت العلامة الأصلية (قرص) حكت النسخة المرحلة بدل التخمين (5-Z4).
    # تُكتب قبل الأصلية: ادعاء مرحلة أقرب قد يُبقي ملفاً جديداً مكانه، وادعاء مرحلة أبعد آمن ما دام
    # التبديل يمضي («تم» لا تُكتب إلا بعد وضع كل شيء). لكن إن فشل استبدال الأصلية ورُجع عن التبديل
    # بقيت النسخة تحكي ما لم يحدث، فالرجوع يطابقها بالأصلية (`_sync_marker_copy`، 5-AA1)
    aside_dir = data_dir / aside_name
    if aside_dir.is_dir():
        _atomic_write_text(data_dir, aside_dir / MARKER_COPY, text)
    _atomic_write_text(data_dir, data_dir / IN_PROGRESS, text)


def _sync_marker_copy(data_dir: Path, aside: Path) -> None:
    """قبل أول نقل في رجوع أو استرداد: النسخة تطابق الأصلية، وإن لم تُقرأ الأصلية تُحذف النسخة (فلا
    تحكي «تم» عن استعادة رُجع عنها وتجعل التشغيل التالي يحذف الجانبي وفيه القاعدة القديمة، 5-AA1).
    وإن تعذّرت كتابتها بالسبب الذي أفشل كتابة «تم» الأصلية (قرص ممتلئ أو قفل) حُذفت — الحذف لا يحتاج
    مساحة — فعلامة أصلية سليمة تكفي التشغيل التالي، وتلفها بلا نسخة توقفٌ واضح لا تخمين (5-AC1).
    وإن تعذّر الحذف أيضاً رُفع الخطأ ليتوقف المستدعي قبل أن ينقل شيئاً."""
    if not aside.is_dir():
        return
    copy = aside / MARKER_COPY
    marker = data_dir / IN_PROGRESS
    text = None
    if marker.is_file() and _read_marker(marker)[0] is not None:
        text = marker.read_text(encoding="utf-8")
    if text is None:
        copy.unlink(missing_ok=True)
        return
    if copy.is_file() and copy.read_text(encoding="utf-8") == text:
        return
    try:
        _atomic_write_text(data_dir, copy, text)
    except OSError as exc:
        log.warning("marker copy could not be rewritten (%s); removing it instead", exc)
        copy.unlink(missing_ok=True)


def _read_copy(aside: Path, data_dir: Path):
    """نسخة العلامة داخل جانبي إن وُجدت وقُرئت وسمّت المجلد نفسه، وإلا None."""
    copy = aside / MARKER_COPY
    if not copy.is_file():
        return None
    parsed = _read_marker(copy, data_dir)
    if parsed[0] != aside or parsed[1] is None:
        return None
    return parsed


def _remove_copy_only_side_folders(data_dir: Path) -> None:
    """جانبي لا يحوي إلا نسخة العلامة بقيةُ قطعٍ بين كتابة النسخة وكتابة الأصلية؛ لا حالة فيه، ولو
    بقي وكان اسمه أحدث (ساعة متقدمة) اتُّبعت نسخته بدل الجانبي الحقيقي عند علامة معطوبة (5-AA2)."""
    for p in data_dir.iterdir():
        if not (p.is_dir() and ASIDE_NAME.match(p.name)):
            continue
        names = [c.name for c in p.iterdir()]
        if names == [MARKER_COPY]:
            shutil.rmtree(p, ignore_errors=True)


def _fsync_path(path: Path) -> None:
    """يثبّت ملفاً أو مجلداً على القرص (5-Z5). أنظمة ترفض `fsync` لمجلد أو ملف: يُسجَّل ولا يوقف،
    فالاستبدال يبقى ذرّياً."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        log.warning("fsync open failed for %s: %s", path, exc)
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        log.warning("fsync failed for %s: %s", path, exc)
    finally:
        os.close(fd)


def _atomic_write_text(data_dir: Path, target: Path, text: str) -> None:
    """كتابة ذرّية (5-Y1): ملف مؤقت بالاسم نفسه في مجلد فرعي (الاستبدال ذرّي على القرص نفسه) ثم
    `fsync` ثم استبدال ثم `fsync` للمجلد؛ انقطاع التيار أثناءها يُبقي الملف السابق سليماً بدل ملف
    ممزق يوقف التشغيل دائماً."""
    tmp_dir = data_dir / TMP_DIR
    tmp_dir.mkdir(exist_ok=True)
    tmp = tmp_dir / target.name
    tmp.write_text(text, encoding="utf-8")
    _fsync_path(tmp)
    os.replace(tmp, target)
    _fsync_path(target.parent)
    try:
        tmp_dir.rmdir()
    except OSError:
        pass  # بقية تُزال عند التشغيل التالي


def _unlink_marker(data_dir: Path) -> bool:
    """فشل حذف العلامة بعد اكتمال الاستعادة لا يُفشلها: التشغيل التالي يكمل التنظيف (5-T8).
    يعيد False إن بقيت؛ بعد رجوع كامل لا تُستأنف الكتابة معها: علامة «وضع» قديمة مع سجل WAL
    جديد تجعل التشغيل التالي يحذف السجل على أنه دخيل."""
    marker = data_dir / IN_PROGRESS
    try:
        marker.unlink(missing_ok=True)
        return True
    except OSError as exc:
        log.warning("restore marker could not be removed; next start cleans up: %s", exc)
        try:
            return not marker.exists()  # فشل الحذف لعلامة لم تُكتب أصلاً ليس بقاءً لها
        except OSError:
            return False


def _read_marker(
    marker: Path, base_dir: Path | None = None
) -> tuple[Path | None, str | None, set | None, dict | None, dict]:
    """(المجلد الجانبي إن كان اسمه بالصيغة المتوقعة، المرحلة أو None لعلامة قديمة بلا مرحلة،
    عناصر الحالة السابقة أو None إن لم تُسجَّل، بيانات حدث الاستعادة أو None، {seq, safety}).
    لا يُقبل اسم من خارج الصيغة (5-S3). `base_dir`: مجلد البيانات حين تُقرأ النسخة من داخل الجانبي."""
    none = (None, None, None, None, {"seq": None, "safety": None})
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        name = data["aside"]
        stage = data.get("stage")
        had = data.get("had")
        event = data.get("event")
        seq, safety = data.get("seq"), data.get("safety")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return none
    if not isinstance(name, str) or not ASIDE_NAME.match(name):
        return none
    extra = {
        "seq": seq if isinstance(seq, int) and not isinstance(seq, bool) else None,
        "safety": safety if isinstance(safety, str) and safety else None,
    }
    if stage not in (STAGE_ASIDE, STAGE_PLACING, STAGE_DONE):
        stage = None
    if not isinstance(had, list) or not all(isinstance(h, str) for h in had):
        had = None
    if not isinstance(event, dict) or not all(
        isinstance(v, (str, type(None))) for v in event.values()
    ):
        event = None
    aside = (base_dir or marker.parent) / name
    return aside, stage, set(had) if had is not None else None, event, extra


# أحداث استعادة اكتملت ثم قُتلت العملية قبل تسجيلها؛ تُسجَّل بعد الترحيل (`record_pending_events`)
_PENDING_EVENTS: list[dict] = []


def record_pending_events() -> int:
    """يسجّل `RestoreEvent` لاستعادة اكتملت وقُتلت العملية بعد مرحلة «تم» قبل تسجيله (5-U2).

    يُستدعى من `migrate_with_safety` بعد الترحيل، لأن القاعدة المستعادة قد تكون من مخطط أقدم قبله.
    معرّف النسخة مع معرّف تشغيل الاستعادة يمنعان التكرار إن سُجِّل الحدث في العملية الأصلية وبقيت
    العلامة (ملف مفتوح) أو تعذّر حذفها.
    """
    recorded, consumed = 0, 0
    while _PENDING_EVENTS:
        ev = _PENDING_EVENTS.pop(0)
        consumed += 1
        try:
            recorded += _record_event(ev)
        except Exception:  # noqa: BLE001 — علامة معطوبة (حرف بديل، مسار طويل) لا توقف التشغيل (5-V5)
            log.exception("pending restore event could not be recorded; dropped")
    if consumed:
        _unlink_marker(paths.data_dir())  # علامة «تم» بقيت حتى هنا (5-V3)
    return recorded


def _record_event(ev: dict) -> int:
    from backend.accounts.models import User

    from .models import RestoreEvent

    try:
        backup_id = uuid.UUID(str(ev.get("backup_id")))
    except ValueError:
        log.warning("pending restore event with a bad backup_id ignored")
        return 0
    previous_run = str(ev.get("previous_run_id") or "")[:32]
    if RestoreEvent.objects.filter(backup_id=backup_id, previous_run_id=previous_run).exists():
        return 0
    performer = ev.get("performed_by")
    try:
        if performer is not None and not User.objects.filter(pk=performer).exists():
            performer = None  # المنفّذ من القاعدة السابقة وليس في المستعادة (5-T5)
    except Exception:  # noqa: BLE001 — معرّف معطوب في العلامة
        performer = None
    safety = str(ev.get("safety_copy_path") or "")
    try:
        safety_ok = bool(safety) and Path(safety).exists()
    except (OSError, ValueError):
        safety_ok = False
    RestoreEvent.objects.create(
        backup_id=backup_id,
        source_path=str(ev.get("source_path") or "")[:500],
        performed_by_id=performer,
        previous_run_id=previous_run,
        safety_copy_path=safety if safety_ok else "",
        result="restored",
        detail=f"{ev.get('detail') or ''}; recorded_at_next_start"[:500],
    )
    return 1


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _db_files(live_db: Path) -> dict:
    return {
        "store.db": live_db,
        "store.db-wal": Path(str(live_db) + "-wal"),
        "store.db-shm": Path(str(live_db) + "-shm"),
    }


def _remove_foreign_db_files(live_db: Path, foreign: set) -> None:
    """ما في مكان القاعدة وسجلها وليس القديمة: الجديدة، أو قاعدة فارغة أنشأها اتصال عرضي أثناء
    النافذة (5-T1)، مع سجل WAL/SHM الذي لو بقي طُبِّق على القاعدة المُعادة. يُزال فقط ما ثبت أن
    قديمه في الجانبي أو لم يكن له قديم؛ سجل لم يُنحَّ بعد هو سجل القاعدة القديمة بالتزاماته."""
    files = _db_files(live_db)
    first_error: OSError | None = None
    for name in ("store.db-wal", "store.db-shm", "store.db"):
        if name in foreign:
            try:
                files[name].unlink(missing_ok=True)
            except OSError as exc:  # ملف مقفول: يُزال ما أمكن ثم يُبلَّغ (الرجوع يتوقف بالمشكلة)
                first_error = first_error or exc
    if first_error is not None:
        raise first_error


def _restore_item(src: Path, dst: Path, overwrite: bool, was_there: bool) -> bool:
    """يعيد عنصراً من الجانبي. الوجهة الموجودة: مجلد فارغ يُزال (أُعيد إنشاؤه أثناء النافذة)؛
    غيره يُستبدل إن `overwrite` (بعد مرحلة الوضع: ما في مكانه من النسخة الجديدة) وإلا يُتخطّى
    (5-S1). عنصر غاب من الجانبي: إن كان للحالة السابقة (`was_there`) فقد أُعيد في محاولة سابقة
    أو لم يُنحَّ أصلاً فيُترك (5-T3)؛ وإلا فما في مكانه من النسخة الجديدة يُزال (5-T4)."""
    if not src.exists():
        if overwrite and not was_there and dst.exists():
            _remove(dst)
        return True
    if dst.exists():
        if dst.is_dir() and not any(dst.iterdir()):
            dst.rmdir()
        elif overwrite:
            _remove(dst)
        else:
            return False
    os.rename(src, dst)
    return True


def _no_database(aside) -> None:
    raise BackupError(
        "قاعدة البيانات غائبة بعد استعادة مقطوعة ولا أثر يُعيدها؛ لا تستعمل التطبيق. "
        f"استعد آخر نسخة أمان من: {paths.backups_dir()}"
        + (f"؛ المجلد الجانبي: {aside}" if aside else "")
    )


def recover_interrupted() -> str:
    """عند التشغيل: إن قُتلت العملية أثناء التبديل، تُستكمل الاستعادة أو تُعاد الحالة السابقة.

    العلامة تحمل المرحلة: "aside" (التنحية) أو "placing" (الوضع) → الاستعادة لم تكتمل فتعود
    الحالة السابقة كاملة (قاعدة وإعدادات ووسائط) ويعيد المالك الاستعادة؛ "done" → اكتملت وبقي
    التنظيف (5-T2). ما في مكان القاعدة وقديمتها في الجانبي (أو لم تكن) ليس القديمة: الجديدة أو
    قاعدة فارغة أنشأها اتصال عرضي (5-T1). الإرجاع يضع القاعدة آخراً، والعلامة تبقى حتى يكتمل،
    فالتشغيل التالي يستأنف ما توقف (5-T3). علامة قديمة بلا مرحلة والقاعدة في مكانها: لا يُلمس شيء.

    يعيد "clean"، "completed"، "rolled_back"، "rolled_back_partial" (تُخطّي ما وجهته موجودة؛
    الجانبي يُبقى ولا يُحذف منه شيء، 5-S1) أو "kept_side_folder". يرفع BackupError ويُبقي العلامة
    إن لم تعد القاعدة (5-S2): لا تشغيل على فراغ.
    """
    data_dir = paths.data_dir()
    marker = data_dir / IN_PROGRESS
    # فك مرحلي قُطع قبل أي مساس بالحي (لا علامة بعد): بقية عابرة تُزال دائماً
    shutil.rmtree(data_dir / ".restore-staging", ignore_errors=True)
    shutil.rmtree(data_dir / TMP_DIR, ignore_errors=True)
    live_db = paths.db_path()
    Path(str(live_db) + RESTORING_SUFFIX).unlink(missing_ok=True)  # إعادة من نسخة الأمان قُطعت
    if not marker.is_file():
        _remove_copy_only_side_folders(data_dir)  # قطع بين النسخة والعلامة: لا حالة فيه (5-AA2)
        return "clean"
    aside, stage, had, event, extra = _read_marker(marker)
    if aside is None:
        # علامة لا تُقرأ (معطوبة، أو ممزقة من إصدار قبل D-152): المجلدات الجانبية بالصيغة الصارمة
        # هي الدليل (5-Y1). جانبي فارغ بقيةٌ تُزال؛ لا شيء يُستعاد → العلامة بقية تُزال. وإلا فالجانبي
        # الحقيقي هو الذي تسمّيه نسخةٌ صالحة بداخله لا الأحدث اسماً (بقية رجوع ناقص قديم قد تحمل اسماً
        # أحدث بساعة متقدمة، 5-AA3)؛ نسخة واحدة صالحة تحكي المرحلة (5-Z4)، ولا نسخة أو أكثر من واحدة
        # → توقف واضح يسمّي كل المجلدات ولا يقترح حذف شيء: التخمين كان يخلط القاعدة القديمة بإعدادات
        # جديدة أو يترك بيعاً في الجانبي. جانبي لا يحوي إلا النسخة **يُقرأ هنا ولا يُزال**: بعد رجوع
        # أعاد كل شيء والقاعدة بلا آخر التزاماتها تكون نسخته السجل الوحيد لنسخة الأمان وآخر تسلسل
        # (5-AB1)؛ إزالته بقيةً تخص التشغيل النظيف بلا علامة وبدء الاستعادة وحدهما
        dirs = [p for p in data_dir.iterdir() if p.is_dir() and ASIDE_NAME.match(p.name)]
        for p in dirs:
            if not any(p.iterdir()):
                p.rmdir()
        candidates = sorted(p for p in dirs if p.exists())
        if not candidates:
            if not live_db.exists():
                _no_database(None)
            _unlink_marker(data_dir)
            return "clean"
        readable = [c for c in (_read_copy(p, data_dir) for p in candidates) if c is not None]
        if len(readable) != 1:
            raise BackupError(
                "علامة الاستعادة لا تُقرأ ولا نسخة صالحة واحدة لها في المجلدات الجانبية؛ لا تستعمل "
                "التطبيق ولا تحذف شيئاً. ما في مكان القاعدة باقٍ، والحالة السابقة أو جزء منها في: "
                f"{'، '.join(str(p) for p in candidates)}؛ ونسخة الأمان المأخوذة قبل الاستعادة في: "
                f"{paths.backups_dir()}. راجع الدعم بهذه المسارات"
            )
        aside, stage, had, event, extra = readable[0]
        if stage == STAGE_DONE and not live_db.exists():
            # «تم» تعني قاعدة جديدة في مكانها؛ غيابها يكذّب النسخة (رجوع ناقص لم يطابقها): لا حذف
            # للجانبي وفيه القاعدة القديمة (5-AA1)
            raise BackupError(
                "نسخة علامة الاستعادة تقول إن الاستعادة اكتملت لكن قاعدة البيانات غائبة من مكانها؛ "
                f"لا تستعمل التطبيق ولا تحذف شيئاً. المجلد الجانبي: {aside}؛ ونسخة الأمان المأخوذة "
                f"قبل الاستعادة في: {paths.backups_dir()}. راجع الدعم بهذه المسارات"
            )
        log.warning("unreadable restore marker; stage %s read from its copy in %s", stage, aside)
    if stage == STAGE_DONE:
        if aside is not None:
            shutil.rmtree(aside, ignore_errors=True)
        if event is None:
            _unlink_marker(data_dir)
        else:
            # قُتلت العملية بعد «تم» وقبل تسجيل الحدث (5-U2): يُسجَّل بعد الترحيل، والعلامة تبقى
            # حتى يُسجَّل فلا يضيع إن فشل الترحيل أو قُتل (5-V3)؛ المعرّفان يمنعان التكرار
            _PENDING_EVENTS.append(event)
        return "completed"
    if stage is None and live_db.exists():
        marker.unlink(missing_ok=True)
        return "kept_side_folder" if aside is not None and aside.exists() else "clean"
    had_db = had is None or "store.db" in had
    in_aside = (
        {n for n in _db_files(live_db) if (aside / n).exists()}
        if aside is not None and aside.is_dir()
        else set()
    )
    has_old_db = "store.db" in in_aside
    if had_db and not has_old_db and not live_db.exists():
        raise BackupError(
            "قاعدة البيانات غائبة بعد استعادة مقطوعة ولا أثر يُعيدها؛ لا تستعمل التطبيق. "
            f"استعد آخر نسخة أمان من: {paths.backups_dir()}"
        )
    # دخيل = قديمه في الجانبي، أو لم يكن للحالة السابقة أصلاً (العلامة تحكي)
    foreign = in_aside | (
        {n for n in _db_files(live_db) if n not in had} if had is not None else set()
    )
    if aside is not None and _read_marker(marker)[0] is not None:
        # النسخة تُطابَق بالأصلية قبل أول نقل (5-AB2): لو قُطع الاسترداد ثم تلفت الأصلية لم تحكِ النسخة
        # «تم» عن استعادة رُجع عنها فيُحذف الجانبي وفيه سجل القاعدة القديمة. إن لم تُضبط ولا تُحذف
        # (5-AC1) لا يُنقل شيء: الأصلية سليمة والحالة كما هي
        try:
            _sync_marker_copy(data_dir, aside)
        except OSError as exc:
            raise BackupError(
                "تعذّر ضبط نسخة علامة الاستعادة قبل إعادة الحالة السابقة؛ لم يُنقل شيء ولم يُمس. "
                f"حرّر الملف {aside / MARKER_COPY} (برنامج يمسكه) ثم أعد التشغيل، أو راجع الدعم: "
                f"{exc}"
            ) from exc
    _remove_foreign_db_files(live_db, foreign)
    overwrite = stage == STAGE_PLACING
    skipped = []
    if aside is not None and aside.is_dir():
        skipped = [
            name
            for name in RECOVER_ORDER
            if not _restore_item(
                aside / name, data_dir / name, overwrite, was_there=had is None or name in had
            )
        ]
    if had_db and not live_db.exists():
        raise BackupError(
            "تعذّر استرداد قاعدة البيانات من استعادة مقطوعة؛ لا تستعمل التطبيق. "
            f"الحالة السابقة في: {aside}"
        )
    from_safety = _recover_commits_from_safety(live_db, extra)
    if aside is not None:
        (aside / MARKER_COPY).unlink(missing_ok=True)  # أدّت دورها؛ ليست من الحالة السابقة
    leftovers = aside is not None and aside.is_dir() and any(aside.iterdir())
    if not _unlink_marker(data_dir):  # الجانبي ما زال كاملاً: توقف لا تشغيل بعلامة قديمة
        raise BackupError(
            "أُعيدت الحالة السابقة لكن تعذّر حذف علامة الاستعادة المقطوعة؛ "
            f"احذف الملف {data_dir / IN_PROGRESS} ثم أعد التشغيل"
        )
    if skipped or leftovers:
        return "rolled_back_partial"
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)
    return "rolled_back_from_safety" if from_safety else "rolled_back"


def _recover_commits_from_safety(live_db: Path, extra: dict) -> bool:
    """القاعدة المُعادة يجب أن تحمل آخر تسلسل كان قبل التبديل (في العلامة). إن لم تحمله فسجل WAL
    ضاع (اتصال دخيل أُغلق أو ملف مقفول على Windows): تُعاد من نسخة الأمان المأخوذة قبل الاستعادة
    وهي تحمل كل الالتزامات (5-X1) بدل أن تُفتح ناقصة بصمت؛ وإن غابت النسخة توقف التشغيل."""
    seq = extra.get("seq")
    if seq is None or not live_db.exists():
        return False
    now = _last_sequence(live_db)
    if now == seq:
        return False
    if now is not None and now > seq:
        # القاعدة أحدث من العلامة (التزام بعد قراءة التسلسل): تُبقى كما هي، لا تُستبدل بأقدم (5-Y4)
        log.warning("database ahead of the restore marker (%s > %s); kept as is", now, seq)
        return False
    safety = Path(extra["safety"]) if extra.get("safety") else None
    if safety is None or not safety.is_file() or _last_sequence(safety) != seq:
        raise BackupError(
            "القاعدة المُعادة بعد استعادة مقطوعة لا تحمل آخر التزاماتها "
            f"(التسلسل {now} والمتوقع {seq})، ونسخة الأمان غير متاحة؛ لا تستعمل التطبيق. "
            f"نسخة الأمان المتوقعة: {safety}"
        )
    try:
        check_integrity(safety)
    except CorruptArchiveError as exc:
        raise BackupError(f"نسخة الأمان قبل الاستعادة معطوبة؛ لا تستعمل التطبيق: {exc}") from exc
    for leftover in _db_files(live_db).values():
        if leftover != live_db:
            leftover.unlink(missing_ok=True)
    # ملف مؤقت بجوار القاعدة ثم فحص سلامة ثم استبدال ذرّي (5-Z1): انقطاع التيار أثناء النسخ كان يترك
    # قاعدة معطوبة في مكانها يقبلها التشغيل التالي لأن التسلسل وحده كان يُفحص
    tmp = Path(str(live_db) + RESTORING_SUFFIX)
    tmp.unlink(missing_ok=True)
    shutil.copyfile(safety, tmp)
    _fsync_path(tmp)
    try:
        check_integrity(tmp)
    except CorruptArchiveError as exc:
        tmp.unlink(missing_ok=True)
        raise BackupError(
            f"تعذّرت إعادة القاعدة من نسخة الأمان (وصلت تالفة)؛ لا تستعمل التطبيق: {exc}"
        ) from exc
    if _last_sequence(tmp) != seq:
        tmp.unlink(missing_ok=True)
        raise BackupError("تعذّرت إعادة القاعدة من نسخة الأمان؛ لا تستعمل التطبيق")
    os.replace(tmp, live_db)
    _fsync_path(live_db.parent)
    log.warning("restored database lacked its last commits; put back from safety copy %s", safety)
    return True


def restore_live(archive: Path, key: bytes, performed_by=None):
    """استعادة واحدة في العملية (5-X4): الثانية تُرفض قبل أي مساس؛ التفاصيل في `_restore_live`."""
    if not _RESTORE_LOCK.acquire(blocking=False):
        raise BackupError("استعادة أخرى جارية؛ انتظر انتهاءها")
    try:
        return _restore_live(archive, key, performed_by)
    finally:
        _RESTORE_LOCK.release()


def _restore_live(archive: Path, key: bytes, performed_by=None):
    """يستبدل قاعدة التشغيل بعد نسخة أمان، بتبديل منضبط يُرجَع عنه بالكامل عند أي فشل.

    الترتيب (أمر العمل 7.3): فحص الحزمة والإصدار والمساحة → فك مرحلي مع كل الفحوص (قبل أي
    مساس بالحي) → إيقاف الكتابة وإغلاق الاتصالات → نسخة أمان مُتحقَّق منها → تنحية الحالة
    الحالية جانباً (إعادة تسمية) → وضع الجديدة → RestoreEvent. أي فشل بعد إيقاف الكتابة يُعيد
    القاعدة والإعدادات والوسائط السابقة ويستأنف الكتابة. بعد النجاح يجب إعادة التشغيل (run_id جديد).
    أثناء النافذة لا يفتح أي طلب اتصالاً بالقاعدة (`runtime.switching`)، وإلا أنشأ قاعدة فارغة
    في مكان المنحّاة (5-T1).
    """
    from django.db import connections

    from backend.accounts.models import User

    from .models import RestoreEvent

    try:
        data_dir = paths.data_dir()
        backups_dir = paths.backups_dir()
    except OSError as exc:  # قرص للقراءة فقط أو ممتلئ: خطأ واضح لا 500 (5-T8)
        raise BackupError(f"تعذّر تهيئة مجلدات الاستعادة: {exc.strerror or exc}") from exc
    manifest = inspect(archive)
    _check_schema(manifest)
    check_space(data_dir, manifest)
    _remove_copy_only_side_folders(data_dir)  # بقية قطع سابق في العملية نفسها (5-AA2)
    staging = data_dir / ".restore-staging"
    ex = extract(archive, key, staging)  # يفشل هنا قبل أي مساس بالقاعدة الحية

    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    safety = backups_dir / f"safety-before-restore-{stamp}.db"
    aside = data_dir / f".restore-previous-{stamp}"
    previous_run = runtime.RUN_ID
    live_db = paths.db_path()
    wal_shm = (Path(str(live_db) + "-wal"), Path(str(live_db) + "-shm"))

    runtime.stop_accepting_writes()
    # النافذة تُغلق أولاً فلا يدخل طلب جديد، ثم يُنتظر ما اجتازها قبل ذلك (كتابةً وقراءةً) حتى
    # ينتهي: لا كتابة بعد لقطة الأمان (5-W5) ولا اتصال يفتح القاعدة أثناء التبديل (5-X1)
    runtime.begin_switch()
    if not _wait_for_inflight_requests():
        runtime.end_switch()
        runtime.resume_writes()
        shutil.rmtree(staging, ignore_errors=True)
        raise BackupError(
            "طلبات كتابة أو قراءة جارية لم تنتهِ في الوقت المتاح؛ لم تُمس القاعدة. أعد المحاولة"
        )
    connections.close_all()
    # آخر تسلسل كما تراه القاعدة بالتزاماتها كلها: بعد رجوع كامل يجب أن يُقرأ هو نفسه، وإلا فاتصال
    # من خيط آخر فتح القاعدة أثناء النافذة ويمسك فهرس سجل قديماً فتخفى الالتزامات الأخيرة على كل
    # اتصال في هذه العملية حتى إعادة التشغيل (5-V2، D-145)
    seq_before = _last_sequence(live_db) if live_db.exists() else None
    marker_written = False  # لا نقل للقاعدة بلا علامة تحكي للتشغيل التالي (5-W2)
    try:
        if live_db.exists():
            snapshot_database(live_db, safety)  # تفحص سلامة نسخة الأمان قبل المتابعة
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        runtime.end_switch()
        runtime.resume_writes()
        raise BackupError(f"تعذّر أخذ نسخة أمان من الحالة الحالية؛ لم تُمس القاعدة: {exc}") from exc

    media_target = data_dir / "media"  # دون إنشاء تلقائي؛ paths.media_dir() ينشئ المجلد
    moved: dict[str, Path | None] = {}  # المفتاح موجود = نُحّي بنجاح (القيمة None = لم يكن موجوداً)
    try:
        had = [
            name
            for name, path in (
                ("store.db", live_db),
                ("store.db-wal", wal_shm[0]),
                ("store.db-shm", wal_shm[1]),
                ("settings.json", data_dir / "settings.json"),
                ("media", media_target),
            )
            if path.exists()
        ]
        # بصمة ما سيُنحّى (الحجم والوقت): الرجوع يتحقق أن ما عاد هو هو؛ اتصال دخيل يفتح المسار أثناء
        # النافذة قد يعيد ضبط سجل WAL في مكانه بلا أن يغيبه (5-V2)
        signatures = {}
        for name, path in (
            ("store.db", live_db),
            ("store.db-wal", wal_shm[0]),
            ("settings.json", data_dir / "settings.json"),
        ):
            if path.is_file():
                st = path.stat()
                signatures[name] = (st.st_size, st.st_mtime_ns)
    except OSError as exc:
        # ملف اختفى بين الفحص والبصمة (اتصال يُغلق فيحذف سجله، 5-Y3): لم يُمس شيء بعد، فخطأ واضح
        # لا 500 والنافذة تُفتح من جديد
        shutil.rmtree(staging, ignore_errors=True)
        runtime.end_switch()
        runtime.resume_writes()
        raise BackupError(
            f"تغيّرت ملفات القاعدة قبل بدء التبديل؛ لم تُمس القاعدة. أعد المحاولة: {exc}"
        ) from exc
    event_data = {  # يُسجَّل في التشغيل التالي إن قُتلت العملية بعد «تم» (5-U2)
        "backup_id": str(manifest.backup_id),
        "source_path": str(archive),
        "performed_by": str(performed_by.pk) if performed_by is not None else None,
        "previous_run_id": previous_run,
        "safety_copy_path": str(safety),
        "detail": f"last_sequence={manifest.last_sequence}; requires_restart",
    }
    marker_kw = {"seq": seq_before, "safety": safety if safety.exists() else None}
    try:
        aside.mkdir(parents=True, exist_ok=True)
        # علامة «استعادة جارية» بمرحلتها: لو قُتلت العملية أعاد التشغيل التالي الحالة السابقة
        _write_marker(data_dir, aside.name, stamp, STAGE_ASIDE, had, **marker_kw)
        marker_written = True
        # القاعدة السابقة تُنحّى مع ملفي WAL وSHM لا يُحذفان: قد يحويان التزامات لم تُنقل بعد
        # (اتصال في خيط آخر)، ويعودون معاً عند الرجوع. الجديدة لا تجد سجلاً قديماً يُطبَّق عليها.
        # السجل وفهرسه قبل القاعدة (D-145): اتصال دخيل يفتح المسار بعد تنحية القاعدة وقبل سجلها
        # يرى قاعدة فارغة فيحذف SQLite سجلاً لا يطابقها أو يعيد ضبطه (5-V2)؛ بعد تنحية السجل أولاً لا
        # يجد ما يمسه، وما ينشئه في مكان القاعدة دخيل يُزال. وفحص البصمة بعد الرجوع يبقى دفاعاً ثانياً.
        moved["wal"] = _move_aside(wal_shm[0], aside, "store.db-wal")
        moved["shm"] = _move_aside(wal_shm[1], aside, "store.db-shm")
        moved["db"] = _move_aside(live_db, aside, "store.db")
        moved["settings"] = _move_aside(data_dir / "settings.json", aside, "settings.json")
        moved["media"] = _move_aside(media_target, aside, "media")
        # مرحلة «الوضع» قبل وضع القاعدة: قتل من هنا حتى مرحلة «تم» يُرجَع عنه كاملاً (5-S5)
        _write_marker(data_dir, aside.name, stamp, STAGE_PLACING, had, **marker_kw)
        # القديمة وسجلها كلها في الجانبي الآن: ما في مكانها قاعدة فارغة وسجلها من اتصال عرضي (5-T1)
        _remove_foreign_db_files(live_db, set(_db_files(live_db)))
        os.replace(ex.db_path, live_db)
        if ex.settings_path:
            os.replace(ex.settings_path, data_dir / "settings.json")
        if ex.media_dir:
            if media_target.is_dir():
                # أُعيد إنشاؤه فارغاً أثناء النافذة (paths.media_dir() من طلب للشعار)؛ لولا
                # إزالته لانتقلت الوسائط الجديدة إلى media/media/
                media_target.rmdir()  # غير فارغ → OSError → رجوع كامل
            _rename_only(ex.media_dir, media_target, "الوسائط الجديدة إلى مكانها")
        _fsync_path(data_dir)  # الأسماء الجديدة على القرص قبل إعلان «تم» (5-Z5)
        # مرحلة «تم» قبل التنظيف: قتل أثناء حذف الجانبي لا يعود إلى قاعدة قديمة ناقصة (5-T2)
        _write_marker(data_dir, aside.name, stamp, STAGE_DONE, had, event_data, **marker_kw)
    except BaseException as exc:
        if not isinstance(exc, Exception):
            runtime.end_switch()
            raise  # قتل حقيقي (KeyboardInterrupt/SystemExit): العلامة تحكي للتشغيل التالي
        # رجوع كامل، خطوة خطوة ولا تُسقط خطوةٌ فاشلة ما بعدها (5-N1): لا يُمس إلا ما تحرّك فعلاً.
        # ما لم يُنحَّ (فشلت تنحيته أو لم نصل إليه) هو الأصل في مكانه، وWAL/SHM الحية معه.
        problems: list[str] = []
        commits_at_risk = False

        def step(fn) -> bool:
            try:
                fn()
                return True
            except Exception as err:  # noqa: BLE001
                problems.append(str(err))
                return False

        if marker_written and not step(lambda: _sync_marker_copy(data_dir, aside)):
            # النسخة قد تحكي «تم» (كُتبت قبل أصلية فشل استبدالها): تُطابَق بالأصلية **قبل أول نقل**
            # (5-AA1، 5-AB2)؛ قطع أثناء الرجوع ثم تلف الأصلية كان يجد نسخة «تم» فيحذف التشغيل التالي
            # الجانبي وفيه سجل القاعدة القديمة ويسجّل استعادة لم تحدث. وإن لم تُضبط ولا تُحذف (5-AC1)
            # لا يُنقل شيء: الأصلية «وضع» سليمة فيعيد التشغيل التالي كل شيء منها
            runtime.require_restart()
            raise BackupError(
                f"فشلت الاستعادة: {exc}؛ وتعذّر ضبط نسخة علامة الاستعادة فلم تُعَد الحالة السابقة "
                "بعد. أغلق التطبيق وأعد تشغيله لتُستكمل إعادة الحالة السابقة آلياً؛ "
                f"ما لم يُعَد بعدُ في: {aside}؛ ونسخة الأمان المأخوذة قبل الاستعادة: {safety}"
            ) from exc
        # ما نُحّي (أو لم يكن موجوداً) فما في مكانه الآن ليس القديم — الجديدة أو قاعدة فارغة
        # أنشأها اتصال عرضي (5-T1) — فيُزال قبل إعادته. سجل لم تُدرَك تنحيته هو سجل القديمة.
        foreign = {
            n
            for n, key in (("store.db", "db"), ("store.db-wal", "wal"), ("store.db-shm", "shm"))
            if key in moved
        }
        step(lambda: _remove_foreign_db_files(live_db, foreign))
        for name, src in (("settings", data_dir / "settings.json"), ("media", media_target)):
            if name not in moved:
                continue
            if src.exists():
                step(lambda s=src: _remove(s))
            if moved[name]:
                step(lambda n=name, s=src: _rename_only(moved[n], s, f"{n} إلى مكانه"))
        # القاعدة أولاً ثم سجلها وفهرسه، ولا يعودان إلا وقاعدتهما في مكانها: سجل بجوار ما ليس
        # قاعدته (نسخة أمان أو ملف دخيل) يُدمج فيه أو يُعاد ضبطه عند أول فتح فتضيع التزاماته
        # (5-V1)؛ وإن لم تعد القاعدة بقي سجلها معها في الجانبي ولا تُوضع نسخة الأمان مكانها.
        db_home = True  # القديمة في مكانها: لم تُنحَّ، أو عادت الآن
        if moved.get("db"):
            db_home = step(lambda: _rename_only(moved["db"], live_db, "db إلى مكانه"))
        parked: list[str] = []
        for name, path in (("wal", wal_shm[0]), ("shm", wal_shm[1])):
            if db_home:
                if moved.get(name):
                    step(lambda n=name, p=path: _rename_only(moved[n], p, f"{n} إلى مكانه"))
            elif moved.get(name) is None and path.exists():
                # القاعدة في الجانبي وسجلها ما زال في مكانه: يُلحق بها هناك، وإلا أعاد أول فتح خارجي
                # للمسار الغائب ضبطه أو دمجه في ملف ليس قاعدته (5-V1)؛ الاسترداد يعيدهما معاً
                if step(lambda n=name, p=path: _rename_only(p, aside / p.name, f"{n} إلى الجانبي")):
                    parked.append(path.name)
        shutil.rmtree(staging, ignore_errors=True)
        # كل ما كان للحالة السابقة يجب أن يكون في مكانه كما كان؛ ما غاب أو تغيّر (اتصال دخيل أعاد
        # ضبط السجل أو حذفه، 5-V2) مشكلة: لا «أُعيدت الحالة السابقة» وصفوفها في نسخة الأمان
        places = {
            "store.db": live_db,
            "store.db-wal": wal_shm[0],
            "store.db-shm": wal_shm[1],
            "settings.json": data_dir / "settings.json",
            "media": media_target,
        }
        for n in had:
            if n in parked:
                continue
            if not places[n].exists():
                problems.append(f"{n} لم يُعَد إلى مكانه")
            elif n in signatures and places[n].is_file():
                st = places[n].stat()
                if (st.st_size, st.st_mtime_ns) != signatures[n]:
                    problems.append(f"{n} تغيّر أثناء الاستعادة")
        if marker_written:
            step(lambda: _sync_marker_copy(data_dir, aside))  # مرة ثانية إن فشلت الأولى
        # يُفحص ولو كانت مشكلات أخرى (5-W1: الدخيل الماسك قد يسبب هو مشكلة ثانية)، لكن فقط وقاعدتنا
        # في مكانها وعلامةٌ مكتوبة تحكي للتشغيل التالي أين البيانات (5-W2)؛ قراءة فاشلة = غير مطابق
        if (
            db_home
            and marker_written
            and seq_before is not None
            and _last_sequence(live_db) != seq_before
        ):
            problems.append(
                "القاعدة لا تُظهر آخر التزاماتها (اتصال آخر فتحها أثناء الاستعادة ويمسكها)"
            )
            commits_at_risk = True
            # الاتصال الماسك يحذف ملف السجل بمساره حين يُغلق (آخر اتصال في WAL): القاعدة وسجلها
            # وفهرسها تُنقل إلى الجانبي فلا يجد في مكانها ما يمسه، ويعيدها التشغيل التالي معاً
            for name, path in (("store.db-shm", wal_shm[1]), ("store.db-wal", wal_shm[0])):
                if path.exists() and not (aside / name).exists():
                    step(lambda n=name, p=path: _rename_only(p, aside / n, f"{n} إلى الجانبي"))
            if live_db.exists() and not (aside / "store.db").exists():
                step(lambda: _rename_only(live_db, aside / "store.db", "db إلى الجانبي"))
        if problems:
            # رجوع ناقص (5-U1): جزء من الحالة السابقة ما زال في الجانبي، أو ما في مكان القاعدة
            # ليس القديمة. لا «أُعيدت الحالة السابقة»: العلامة تبقى بمرحلتها، والنافذة مغلقة فلا
            # يُفتح اتصال على حالة مخلوطة أو قاعدة دخيلة، والكتابة موقوفة، وكل طلب يقول «أعد
            # التشغيل»؛ التشغيل التالي يستكمل الرجوع من الجانبي (ومن أُقفل عليه الملف تحرّر).
            runtime.require_restart()
            wal_hit = commits_at_risk or any("store.db-wal" in p for p in problems)
            raise BackupError(
                f"فشلت الاستعادة: {exc}؛ وتعذّر جزء من إعادة الحالة السابقة: "
                f"{'; '.join(problems)}. "
                "أغلق التطبيق وأعد تشغيله لتُستكمل إعادة الحالة السابقة آلياً"
                + (
                    "، وقد تكون آخر الالتزامات في نسخة الأمان وحدها فيعيدها التشغيل التالي منها"
                    if wal_hit
                    else ""
                )
                + f"؛ ما لم يُعَد بعدُ في: {aside}؛ ونسخة الأمان المأخوذة قبل الاستعادة: {safety}"
            ) from exc
        if not _unlink_marker(data_dir):
            # علامة «وضع» مع كتابة مستأنفة تجعل التشغيل التالي يحذف سجل WAL الجديد على أنه دخيل.
            # وإن كانت العلامة الباقية بمرحلة «تم» (كُتبت ثم فشل إغلاق الملف) سجّل التشغيل التالي
            # استعادةً لم تحدث (5-V4): تُعاد كتابتها بمرحلة «وضع» بلا بيانات حدث ما أمكن.
            try:
                _write_marker(data_dir, aside.name, stamp, STAGE_PLACING, had, **marker_kw)
            except OSError as werr:
                log.warning("stale restore marker could not be rewritten: %s", werr)
            runtime.require_restart()
            raise BackupError(
                f"فشلت الاستعادة وأُعيدت الحالة السابقة: {exc}؛ لكن تعذّر حذف علامة الاستعادة. "
                "أغلق التطبيق وأعد تشغيله"
            ) from exc
        shutil.rmtree(aside, ignore_errors=True)
        runtime.end_switch()
        runtime.resume_writes()
        raise BackupError(f"فشلت الاستعادة وأُعيدت الحالة السابقة: {exc}") from exc
    shutil.rmtree(staging, ignore_errors=True)
    # «أعد التشغيل» لنجاح (N-031، 5-Z2) قبل فتح النافذة: لا طلب يصل إلى عرض بينهما (5-Z6)
    runtime.require_restart(runtime.RESTART_RESTORED)
    runtime.end_switch()
    connections.close_all()
    if performed_by is not None and not User.objects.filter(pk=performed_by.pk).exists():
        performed_by = None  # المنفّذ من القاعدة السابقة وليس في المستعادة (5-T5)
    # السجل قبل حذف العلامة (5-Z3): انقطاع بينهما كان يُضيعه؛ الآن العلامة «تم» تحمل بياناته
    # فيسجّله التشغيل التالي، والمعرّفان يمنعان التكرار
    try:
        event = RestoreEvent.objects.create(
            backup_id=manifest.backup_id,
            source_path=str(archive),
            performed_by=performed_by,
            previous_run_id=previous_run,
            safety_copy_path=str(safety) if safety.exists() else "",
            result="restored",
            detail=f"last_sequence={manifest.last_sequence}; requires_restart",
        )
    except Exception as exc:
        log.exception("restore completed but its event could not be recorded now")
        raise BackupError(
            "اكتملت الاستعادة لكن تعذّر تسجيلها الآن؛ تُسجَّل عند التشغيل التالي. "
            f"أغلق التطبيق وأعد تشغيله: {exc}"
        ) from exc
    # ترتيب الحذف داخل الجانبي غير مضمون: قطع أثناء التنظيف مع تلف الأصلية بعد حذف النسخة → توقف
    # واضح لا تخمين (حد موثّق في D-153/D-154)
    shutil.rmtree(aside, ignore_errors=True)
    if aside.exists():
        # بقية لم تُحذف (ملف مفتوح): العلامة بمرحلة «تم» تبقى فيكمل التشغيل التالي التنظيف
        log.warning("side folder could not be removed fully; next start cleans up: %s", aside)
    else:
        _unlink_marker(data_dir)
    return event
