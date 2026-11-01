"""وضع المدير: استيراد نسخة للقراءة في مساحة مستقلة لا تمس قاعدة التشغيل.

المجلد `reader/<backup_id>/` بمعرّف النسخة؛ إعادة استيراد نفس المعرّف لا تضاعف شيئاً.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

from django.utils import timezone

from backend.platform import paths

from .restore import inspect, restore_to

MARKER = ".imported.json"


def reader_root(backup_id: str) -> Path:
    return paths.reader_dir(backup_id.replace("-", ""))


def import_for_reader(archive: Path, key: bytes) -> tuple[Path, bool]:
    """يعيد (مجلد القراءة، هل استُورد الآن). الاستيراد المكرر يعيد المجلد القائم."""
    manifest = inspect(archive)
    root = reader_root(manifest.backup_id)
    marker = root / MARKER
    if marker.is_file() and (root / "store.db").is_file():
        try:
            if (
                json.loads(marker.read_text(encoding="utf-8")).get("backup_id")
                == manifest.backup_id
            ):
                return root, False
        except (json.JSONDecodeError, OSError):
            pass
    restore_to(archive, key, root)
    _record_import(root / "store.db", manifest, archive)
    marker.write_text(
        json.dumps(
            {
                "backup_id": manifest.backup_id,
                "created_at": manifest.created_at,
                "last_sequence": manifest.last_sequence,
                "imported_at": timezone.now().isoformat(),
                "source": str(archive),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root, True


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
