"""التحديث اليدوي (أمر العمل 10، المرحلة 6): نسخة أمان قبل أي ترحيل، ورجوع كامل إن فشل.

يُثبَّت الإصدار الجديد فوق القديم؛ مجلد البيانات خارج مجلد التطبيق فيبقى كما هو. عند أول تشغيل
للإصدار الجديد: إن وُجدت ترحيلات معلّقة على قاعدة فيها بيانات، تؤخذ لقطة SQLite مُتحقَّق منها،
ثم يُرحَّل؛ وإن فشل الترحيل تُعاد القاعدة من اللقطة ويُرفع خطأ واضح ولا يعمل التطبيق على قاعدة
نصف مرحَّلة. كل محاولة تُسجَّل في `upgrade.json` (لشاشة «التحديث»).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from django.utils import timezone

from backend.platform import paths

log = logging.getLogger(__name__)
HISTORY_LIMIT = 20


class UpgradeError(RuntimeError):
    pass


def pending_migrations() -> list[str]:
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connections["default"])
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f"{m.app_label}.{m.name}" for m, backwards in plan if not backwards]


def _has_data(db: Path) -> bool:
    """قاعدة فيها جداول التطبيق (ليست تثبيتاً جديداً فارغاً)."""
    if not db.exists() or db.stat().st_size == 0:
        return False
    import sqlite3

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='django_migrations'"
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _history_path() -> Path:
    return paths.data_dir() / "upgrade.json"


def history() -> list[dict]:
    try:
        return json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _record(entry: dict) -> None:
    items = ([entry] + history())[:HISTORY_LIMIT]
    tmp = _history_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _history_path())


def _restore(safety: Path, db: Path) -> None:
    """يعيد القاعدة من لقطة الأمان بعد التحقق منها؛ لا يمس القاعدة إن كانت اللقطة معطوبة."""
    from django.db import connections

    from backend.backup.snapshot import check_integrity

    check_integrity(safety)  # قبل أي استبدال
    connections.close_all()
    for leftover in (Path(str(db) + "-wal"), Path(str(db) + "-shm")):
        leftover.unlink(missing_ok=True)
    tmp = db.with_suffix(".restoring")
    shutil.copyfile(safety, tmp)
    os.replace(tmp, db)
    check_integrity(db)


def migrate_with_safety(migrate=None, app_version: str = "") -> dict:
    """يُستدعى من launcher بدل `migrate` المباشر. يعيد ملخص ما حدث."""
    from django.core.management import call_command
    from django.db import connections

    from backend.backup.snapshot import snapshot_database

    migrate = migrate or (lambda: call_command("migrate", interactive=False, verbosity=0))
    # استعادة قُطعت أثناء التبديل: تُعاد الحالة السابقة قبل أي ترحيل. فشل الاسترداد يوقف
    # التشغيل برسالة ولا يُبتلع: وإلا غابت القاعدة فأُنشئت فارغة كتثبيت جديد (5-S2).
    from backend.backup.restore import IN_PROGRESS, record_pending_events, recover_interrupted

    try:
        outcome = recover_interrupted()
    except Exception as exc:
        log.exception("recovery of an interrupted restore failed")
        raise UpgradeError(
            f"استعادة مقطوعة لم يُستكمل استردادها؛ لا تستعمل التطبيق قبل إصلاحها: {exc}"
        ) from exc
    if outcome != "clean":
        log.warning("interrupted restore found at startup: %s", outcome)
    db = paths.db_path()
    if (paths.data_dir() / IN_PROGRESS).exists() and not db.exists():
        raise UpgradeError(
            "استعادة مقطوعة وقاعدة البيانات غائبة؛ لا تستعمل التطبيق. "
            f"استعد آخر نسخة أمان من: {paths.backups_dir()}"
        )
    pending = pending_migrations()
    if not pending:
        record_pending_events()  # استعادة اكتملت وقُتلت قبل تسجيل حدثها (5-U2): بعد الترحيل دائماً
        return {"result": "up_to_date", "pending": []}
    if not _has_data(db):
        migrate()  # تثبيت جديد: لا بيانات لحمايتها
        record_pending_events()
        return {"result": "fresh_install", "pending": pending}

    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    safety = paths.backups_dir() / f"safety-before-update-{stamp}.db"
    connections.close_all()
    snapshot_database(db, safety)  # لقطة متسقة + فحص سلامة؛ تفشل قبل أي ترحيل
    entry = {
        "at": timezone.now().isoformat(),
        "app_version": app_version,
        "pending": pending,
        "safety_copy": str(safety),
    }
    try:
        migrate()
    except Exception as exc:
        log.exception("migration failed; restoring safety copy %s", safety)
        try:
            _restore(safety, db)
        except Exception as restore_exc:  # noqa: BLE001
            log.exception("restore after failed migration also failed")
            _record({**entry, "result": "restore_failed", "error": str(exc)[:300]})
            raise UpgradeError(
                "فشل تحديث قاعدة البيانات وتعذّر إرجاعها آلياً. لا تستعمل التطبيق؛ "
                f"نسخة الأمان: {safety}"
            ) from restore_exc
        _record({**entry, "result": "rolled_back", "error": str(exc)[:300]})
        raise UpgradeError(
            f"تعذّر تحديث قاعدة البيانات وأُعيدت كما كانت قبل التحديث. نسخة الأمان: {safety}"
        ) from exc
    _record({**entry, "result": "migrated"})
    record_pending_events()
    return {"result": "migrated", "pending": pending, "safety_copy": str(safety)}
