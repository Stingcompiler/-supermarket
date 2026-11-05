"""وضع المدير: استيراد نسخة للقراءة في مساحة مستقلة لا تمس قاعدة التشغيل.

المجلد `reader/<backup_id>/` بمعرّف النسخة؛ إعادة استيراد نفس المعرّف لا تضاعف شيئاً، لكنها
تظل تحتاج المفتاح الصحيح: العلامة تحفظ بصمة المفتاح الذي فتحها، وإعادة الفتح بمفتاح آخر تُرفض
(أمر العمل 7.4: الدخول بعبارة الاسترداد). استيراد نسخة أقدم من نسخة مستوردة يُكشف لـAPI ليحذّر.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import uuid
from pathlib import Path

from django.utils import timezone

from backend.platform import paths

from .errors import WrongKeyError
from .manifest import Manifest
from .restore import inspect, restore_to

MARKER = ".imported.json"


def reader_root(backup_id: str) -> Path:
    return paths.reader_dir(backup_id.replace("-", ""))


def _key_check(key: bytes, backup_id: str) -> str:
    """بصمة لا تكشف المفتاح، مربوطة بالنسخة؛ للتحقق عند إعادة الفتح دون فك الحمولة كاملة."""
    return hashlib.sha256(b"raf-reader-key|" + backup_id.encode("utf-8") + b"|" + key).hexdigest()


def _read_marker(root: Path) -> dict | None:
    marker = root / MARKER
    if not (marker.is_file() and (root / "store.db").is_file()):
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):  # ValueError: JSON معطوب أو غير UTF-8
        return None
    return data if isinstance(data, dict) else None


def import_for_reader(archive: Path, key: bytes) -> tuple[Path, bool]:
    """يعيد (مجلد القراءة، هل استُورد الآن). المكرر يعيد المجلد القائم بعد التحقق من المفتاح."""
    manifest = inspect(archive)
    root = reader_root(manifest.backup_id)
    existing = _read_marker(root)
    if existing and existing.get("backup_id") == manifest.backup_id:
        recorded = existing.get("key_check")
        if recorded and hmac.compare_digest(str(recorded), _key_check(key, manifest.backup_id)):
            return root, False
        if recorded:
            raise WrongKeyError("عبارة الاسترداد خاطئة أو الملف تالف")
        # علامة من إصدار سابق بلا بصمة: يُعاد الاستيراد فيتحقق المفتاح على الحمولة نفسها
    restore_to(archive, key, root)
    _record_import(root / "store.db", manifest, archive)
    (root / MARKER).write_text(
        json.dumps(
            {
                "backup_id": manifest.backup_id,
                "store_id": manifest.store_id,
                "created_at": manifest.created_at,
                "last_sequence": manifest.last_sequence,
                "imported_at": timezone.now().isoformat(),
                "source": str(archive),
                "key_check": _key_check(key, manifest.backup_id),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root, True


def newer_imports(manifest: Manifest) -> list[dict]:
    """نسخ سبق استيرادها لنفس المتجر وهي أحدث من هذه (بآخر تسلسل ثم وقت الإنشاء)، الأحدث أولاً.

    لا يُنشئ مجلدات ولا يفتح قواعد؛ يقرأ علامات الاستيراد فقط.
    """
    base = paths.data_dir() / "reader"
    if not base.is_dir():
        return []
    mine = (int(manifest.last_sequence), str(manifest.created_at))
    found = []
    for marker in base.glob(f"*/{MARKER}"):
        data = _read_marker(marker.parent)
        if not data:
            continue
        other_id = data.get("backup_id")
        if not isinstance(other_id, str) or other_id == manifest.backup_id:
            continue  # علامة معطوبة أو النسخة نفسها
        if data.get("store_id") and data["store_id"] != manifest.store_id:
            continue
        # Infinity/NaN/1e400 يقبلها json.loads ويفشل int() بـOverflowError أو ValueError؛ حرف
        # بديل منفرد يمر عبر json ويفشل عند ترميز الرد. علامة كهذه تُهمل لا تُسقط الطلب (5-S5).
        try:
            theirs = (int(data.get("last_sequence", 0)), str(data.get("created_at", "")))
            theirs[1].encode("utf-8")
            other_id.encode("utf-8")  # حرف بديل في المعرّف يفشل عند ترميز الرد أيضاً (5-T7)
        except (TypeError, ValueError, OverflowError):  # UnicodeEncodeError من ValueError
            continue
        if theirs > mine:
            found.append(
                {"backup_id": other_id, "created_at": theirs[1], "last_sequence": theirs[0]}
            )
    found.sort(key=lambda d: (d["last_sequence"], d["created_at"]), reverse=True)
    return found


def _record_import(db: Path, manifest, archive: Path) -> None:
    """صف ImportRecord داخل نسخة القراءة نفسها (قبل فتحها للقراءة فقط)."""
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO backup_import_record "
            "(id, backup_id, path, backup_created_at, last_sequence, imported_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                uuid.UUID(manifest.backup_id).hex,
                str(archive),
                manifest.created_at,
                manifest.last_sequence,
                timezone.now().isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()
