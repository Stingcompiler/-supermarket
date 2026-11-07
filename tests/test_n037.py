"""N-037 (إعادة المراجعة الثالثة عشرة لبوابتَي 3 و5، 2026-11-07). كُتبت لتفشل قبل الإصلاح.

5-AC1 حين تفشل كتابة نسخة العلامة بالسبب نفسه الذي أفشل كتابة «تم» الأصلية (قرص ممتلئ أو قفل)
تُحذف النسخة (الحذف لا يحتاج مساحة) فلا تحكي «تم» عن استعادة رُجع عنها؛ وإن تعذّر حذفها أيضاً توقف
الرجوع والاسترداد قبل أول نقل: علامة أصلية سليمة تكفي التشغيل التالي، وتلفها بلا نسخة توقفٌ واضح
لا تخمين يحذف سجل القاعدة القديمة.
"""

import errno
import json
import os
from pathlib import Path

import pytest

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.core import runtime, upgrade
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart
from tests.test_n026 import _prepare_seq
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import Kill, _reset

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


def _disk_fills_at_the_done_write(mp):
    """بعد كتابة نسخة «تم» يمتلئ القرص: كتابة «تم» الأصلية وكل كتابة نسخة بعدها تفشل."""
    real = restore._atomic_write_text
    state = {"full": False}

    def write(data_dir, target, text):
        if state["full"]:
            raise OSError(errno.ENOSPC, "disk full")
        real(data_dir, target, text)
        if target.name == restore.MARKER_COPY and '"stage": "done"' in text:
            state["full"] = True

    mp.setattr(restore, "_atomic_write_text", write)


def _cut_when_the_wal_goes_back(mp, data):
    real_rename = os.rename
    wal = data / "store.db-wal"

    def ren(src, dst, *a, **kw):
        if Path(dst) == wal and restore.ASIDE_NAME.match(Path(src).parent.name):
            raise Kill("power cut before the WAL goes back")
        return real_rename(src, dst, *a, **kw)

    mp.setattr(restore.os, "rename", ren)


def _copy_cannot_be_deleted(mp):
    real_unlink = os.unlink

    def unlink(path, *a, **kw):
        if str(path).endswith(restore.MARKER_COPY):
            raise PermissionError(errno.EACCES, "copy held")
        return real_unlink(path, *a, **kw)

    mp.setattr(os, "unlink", unlink)


def test_a_copy_that_cannot_be_rewritten_is_deleted_and_the_next_start_stops_clearly(live_store):
    """القرص يمتلئ عند «تم» فتبقى النسخة «تم»؛ انقطاع قبل عودة السجل؛ ثم تلف الأصلية. كان التشغيل
    التالي يتبع النسخة فيحذف الجانبي وفيه السجل ويسجّل استعادة لم تحدث."""
    data = live_store["data"]
    _prepare_seq(data)
    with pytest.MonkeyPatch.context() as mp:
        _disk_fills_at_the_done_write(mp)
        _cut_when_the_wal_goes_back(mp, data)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])
    aside = next(data.glob(".restore-previous-*"))
    assert (aside / "store.db-wal").exists()
    assert (
        json.loads((data / restore.IN_PROGRESS).read_text(encoding="utf-8"))["stage"] == "placing"
    )
    assert not (aside / restore.MARKER_COPY).exists()  # كانت تبقى «تم»
    (data / restore.IN_PROGRESS).write_bytes(b'{"aside": ".restore-prev')
    with pytest.raises(upgrade.UpgradeError, match="علامة الاستعادة"):
        _restart()
    assert (aside / "store.db-wal").exists()  # لا شيء حُذف
    assert RestoreEvent.objects.count() == 0  # لا استعادة مسجَّلة لم تحدث


def test_when_the_copy_can_neither_be_rewritten_nor_deleted_the_rollback_halts_before_moving(
    live_store,
):
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    with pytest.MonkeyPatch.context() as mp:
        _disk_fills_at_the_done_write(mp)
        _copy_cannot_be_deleted(mp)
        with pytest.raises(BackupError, match="أعد تشغيله"):
            restore.restore_live(live_store["archive"], live_store["key"])
    aside = next(data.glob(".restore-previous-*"))
    assert (aside / "store.db").exists() and (aside / "store.db-wal").exists()  # لم يُنقل شيء
    assert runtime.restart_required() and runtime.switching()
    assert _restart() == "up_to_date"  # الأصلية «وضع» سليمة: التشغيل التالي يعيد كل شيء
    assert _rows(data / "store.db") == old_rows
    assert RestoreEvent.objects.count() == 0


def _recovery_state(live_store):
    """الأصلية «وضع» والنسخة «تم» لم تُطابَق في العملية السابقة، والقاعدة القديمة وسجلها في
    الجانبي."""
    data = live_store["data"]
    pristine, old_rows = _prepare_seq(data)
    _reset(data, pristine)
    aside = data / ".restore-previous-20261107-000000"
    aside.mkdir()
    for name in ("store.db-wal", "store.db-shm", "store.db"):
        os.rename(data / name, aside / name)
    (data / "store.db").write_bytes(b"")
    base_marker = {
        "aside": aside.name,
        "started": "20261107-000000",
        "had": ["store.db", "store.db-wal", "store.db-shm", "settings.json", "media"],
        "seq": 43,
    }
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({**base_marker, "stage": "placing"}), encoding="utf-8"
    )
    (aside / restore.MARKER_COPY).write_text(
        json.dumps({**base_marker, "stage": "done"}), encoding="utf-8"
    )
    return data, aside, old_rows


def test_startup_recovery_deletes_a_copy_it_cannot_rewrite_before_moving_anything(live_store):
    data, aside, old_rows = _recovery_state(live_store)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            restore,
            "_atomic_write_text",
            lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.ENOSPC, "disk full")),
        )
        assert _restart() == "up_to_date"
    assert not (aside / restore.MARKER_COPY).exists() if aside.exists() else True
    assert _rows(data / "store.db") == old_rows
    assert RestoreEvent.objects.count() == 0


def test_startup_recovery_stops_before_moving_when_the_copy_cannot_be_fixed(live_store):
    data, aside, _old_rows = _recovery_state(live_store)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            restore,
            "_atomic_write_text",
            lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.ENOSPC, "disk full")),
        )
        _copy_cannot_be_deleted(mp)
        with pytest.raises(upgrade.UpgradeError, match="نسخة علامة الاستعادة"):
            _restart()
    assert (aside / "store.db").exists() and (aside / "store.db-wal").exists()  # لم يُنقل شيء
    assert (data / restore.IN_PROGRESS).exists()
