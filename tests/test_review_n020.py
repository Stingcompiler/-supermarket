"""N-020 (إعادة المراجعة الرابعة لبوابتَي 3 و5). كُتبت لتفشل قبل الإصلاح (خطة المراجعة، القسم 6).

3-T2 قيمة مرتجع الشراء تراكمية من إجمالي البند؛ 3-T3 مرتجع الشراء عبوات كاملة لغير الموزون؛
5-T1 قاعدة فارغة أنشأها اتصال أثناء التبديل لا تُعدّ القاعدة الحية؛ 5-T2 القتل أثناء تنظيف
استعادة اكتملت لا يرجع عنها؛ 5-T3 الاسترداد يُستأنف؛ 5-T4 ما لا مقابل له في الجانبي يُزال عند
الرجوع؛ 5-T5 منفّذ غائب في المستعادة؛ 5-T6 رسالة وضع الوسائط قصيرة؛ 5-T7 علامة قراءة بحرف
بديل في المعرّف؛ 5-T8 أخطاء القرص أثناء الفك المرحلي وحذف العلامة.
"""

import errno
import json
import os
import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest
from django.utils import timezone

from backend.accounts.models import User
from backend.backup import reader, restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.core import runtime, upgrade
from backend.inventory.models import StockBalance
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument
from tests.test_backup import PHRASE, _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_review_n018 import LIVE_ROWS, _client, _move_all_aside
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db

BACKUP_ROWS = [("a", 4500), ("b", 1500)]
NEW_SETTINGS = '{"lang": "ar"}'
OLD_SETTINGS = '{"printer_id": "live"}'


class Kill(BaseException):
    """انقطاع التيار: لا يلتقطه `except Exception`."""


def _assert_old_state(data):
    assert _rows(data / "store.db") == LIVE_ROWS
    assert (data / "settings.json").read_text(encoding="utf-8") == OLD_SETTINGS
    assert sorted(p.name for p in (data / "media").iterdir()) == ["live.png"]
    assert not (data / restore.IN_PROGRESS).exists()
    assert not list(data.glob(".restore-previous-*"))
    assert not (data / ".restore-staging").exists()


def _assert_new_state(data):
    assert _rows(data / "store.db") == BACKUP_ROWS
    assert (data / "settings.json").read_text(encoding="utf-8") == NEW_SETTINGS
    assert (data / "media" / "logo.png").read_bytes() == b"\x89PNG-logo"
    assert (data / "media" / "sounds" / "beep.wav").read_bytes() == b"RIFF-beep"
    assert not (data / restore.IN_PROGRESS).exists()
    assert not list(data.glob(".restore-previous-*"))


def _move_aside_real(data: Path, aside: Path, stage: str) -> None:
    """كما تكتبها `restore_live`: العلامة تحمل المرحلة وما كان للحالة السابقة من عناصر."""
    names = ("store.db", "store.db-wal", "store.db-shm", "settings.json", "media")
    had = [n for n in names if (data / n).exists()]
    aside.mkdir()
    for name in had:
        os.rename(data / name, aside / name)
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({"aside": aside.name, "started": "20260101-000000", "stage": stage, "had": had}),
        encoding="utf-8",
    )


def _empty_sqlite(path: Path) -> None:
    """ما ينشئه اتصال ORM عرضي على مسار غائب: قاعدة فارغة بوضع WAL."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()
    conn.close()
    # اتصال ما زال مفتوحاً في خيط آخر يترك WAL وSHM بجوارها؛ لو بقيا طُبِّقا على القاعدة المُعادة
    Path(str(path) + "-wal").write_bytes(b"\x37\x7f\x06\x82" + b"\0" * 60)
    Path(str(path) + "-shm").write_bytes(b"\0" * 32)


# ---------- 3-T2: قيمة مرتجع الشراء تراكمية ----------


def _return(base, pl, qty_milli, key):
    ret = PurchaseReturn.objects.create(
        purchase=pl.purchase, reason="تالف", created_by=base["users"]["owner"]
    )
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=qty_milli)
    return P.post_purchase_return(base["users"]["owner"], ret.id, key)


@pytest.mark.parametrize(
    "product_key,unit_key,qty,unit_cost,parts",
    [
        ("sugar", "sugar_carton", 1_000, 12_345, [500, 500]),  # كرتونة بـ12,345 نصفين
        ("lentils", None, 1_000, 1_333, [500, 500]),  # كيلو عدس بـ1,333 نصفين
        ("sugar", "sugar_carton", 3_000, 10_001, [1_000, 1_000, 1_000]),  # ثلاث كراتين واحدةً واحدة
        ("lentils", None, 2_000, 777, [333, 333, 334, 1_000]),  # أجزاء غير متساوية
    ],
)
def test_purchase_return_amounts_sum_exactly_to_the_line_total(
    base, product_key, unit_key, qty, unit_cost, parts
):
    owner, product = base["users"]["owner"], base[product_key]
    unit = base[unit_key] if unit_key else None
    p = _purchase(base, [(product, unit, qty, unit_cost)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    line_total = pl.total
    assert outstanding(p.supplier_id) == line_total
    amounts = []
    for i, part in enumerate(parts):
        res = _return(base, pl, part, f"ret{i}")
        amounts.append(res.result["total"])
        assert res.result["total"] >= 0
    assert sum(amounts) == line_total, amounts
    assert outstanding(p.supplier_id) == 0  # المورد ليس مديناً بعد رد كل البضاعة
    p.supplier.refresh_from_db()
    assert p.supplier.payable_balance == 0
    assert StockBalance.objects.get(product=product).qty_milli == 0
    _ok()


# ---------- 3-T3: مرتجع الشراء عبوات كاملة ----------


def test_purchase_return_of_a_fraction_of_a_pack_is_refused_for_non_weighed(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 2_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    # 0.001 كرتونة = 0.012 عبوة: مرفوض؛ نصف كرتونة = 6 عبوات كاملة: مقبول
    with pytest.raises(InvalidDocument, match="صحيحة"):
        _return(base, pl, 1, "frac")
    assert StockBalance.objects.get(product=sugar).qty_milli == 24_000
    assert not PurchaseReturn.objects.filter(status="posted").exists()
    res = _return(base, pl, 500, "half")
    assert res.result["total"] == 6_000
    assert StockBalance.objects.get(product=sugar).qty_milli == 18_000
    # الموزون يقبل الكسور: غرام واحد من كيلو عدس
    lentils = base["lentils"]
    p2 = _purchase(base, [(lentils, None, 1_000, 1_000)])
    P.post_purchase(owner, p2.id, "pur2")
    assert _return(base, p2.lines.get(), 1, "gram").result["total"] == 1
    _ok()


# ---------- 5-T1: قاعدة فارغة أنشأها اتصال أثناء التبديل ----------


def test_recovery_treats_an_orm_created_empty_database_as_foreign(live_store):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_aside_real(data, aside, "aside")
    _empty_sqlite(data / "store.db")  # فحص /health/ أثناء النافذة أنشأ قاعدة فارغة
    assert (data / "store.db-wal").exists()
    out = upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert out["result"] != "fresh_install", out
    assert not (data / "store.db-wal").exists()  # سجل القاعدة الدخيلة لا يُطبَّق على القديمة
    _assert_old_state(data)  # (القراءة بعدها تنشئ WAL فارغاً للقاعدة بوضع WAL)


def test_recovery_keeps_an_unmoved_old_wal_when_the_marker_does_not_say_otherwise(live_store):
    """قُتلت بعد تنحية القاعدة وقبل تنحية سجلها: السجل الحي هو سجل القديمة بالتزاماته، يبقى."""
    data = live_store["data"]
    conn = sqlite3.connect(data / "store.db", isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("INSERT INTO sales_sale VALUES ('d', 7)")  # في WAL فقط
    aside = data / ".restore-previous-20260101-000000"
    aside.mkdir()
    os.rename(data / "store.db", aside / "store.db")
    had = ["store.db", "store.db-wal", "store.db-shm", "settings.json", "media"]
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({"aside": aside.name, "stage": "aside", "had": had}), encoding="utf-8"
    )
    conn.close()
    assert (data / "store.db-wal").stat().st_size > 0
    assert restore.recover_interrupted() == "rolled_back"
    assert _rows(data / "store.db") == LIVE_ROWS + [("d", 7)]


def test_recovery_with_legacy_marker_and_a_live_database_is_untouched(live_store):
    # علامة من إصدار سابق بلا مرحلة: السلوك القديم (لا يُلمس شيء) يبقى
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000001"
    aside.mkdir()
    (aside / "store.db").write_bytes(b"old")
    (data / restore.IN_PROGRESS).write_text(json.dumps({"aside": aside.name}), encoding="utf-8")
    assert restore.recover_interrupted() == "kept_side_folder"
    assert _rows(data / "store.db") == LIVE_ROWS


def test_in_process_rollback_removes_a_foreign_database_before_putting_the_old_back(
    live_store, monkeypatch
):
    """Windows بلا قتل: اتصال أنشأ قاعدة فارغة في مكان الحية فيفشل وضع الجديدة؛ تعود القديمة."""
    data = live_store["data"]
    live_db = paths_db = data / "store.db"  # noqa: F841
    real_replace, real_rename = os.replace, os.rename

    def replace_like_windows(src, dst, *a, **kw):
        if Path(dst) == paths_db:
            _empty_sqlite(live_db)  # الاتصال الصحي أنشأها لحظة التبديل
            raise PermissionError(errno.EACCES, "The process cannot access the file")
        return real_replace(src, dst, *a, **kw)

    def rename_like_windows(src, dst, *a, **kw):
        if Path(dst).is_file():
            raise FileExistsError(
                errno.EEXIST, "Cannot create a file when that file already exists"
            )
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", replace_like_windows)
    monkeypatch.setattr(restore.os, "rename", rename_like_windows)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    assert _rows(live_db) == LIVE_ROWS  # لا قاعدة بلا جداول
    assert runtime.accepting_writes()
    assert not (data / restore.IN_PROGRESS).exists()
    assert not list(data.glob(".restore-previous-*"))


def test_health_check_does_not_open_the_database_while_switching(live_store, monkeypatch):
    """الدفاع الأول: أثناء التبديل لا يفتح فحص الحالة اتصالاً فينشئ قاعدة فارغة."""
    from backend.core import views as core_views

    data = live_store["data"]
    real_replace = os.replace
    seen = {}

    def probe_during_switch(src, dst, *a, **kw):
        if Path(dst) == data / "store.db":
            assert not (data / "store.db").exists()
            seen["db_ok"] = core_views._db_ok()
            seen["created"] = (data / "store.db").exists()
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", probe_during_switch)
    restore.restore_live(live_store["archive"], live_store["key"])
    assert seen == {"db_ok": False, "created": False}


# ---------- 5-T2: القتل أثناء تنظيف استعادة اكتملت ----------


def test_kill_while_removing_the_side_folder_after_success_keeps_the_new_state(
    live_store, monkeypatch
):
    data = live_store["data"]
    real_rmtree = shutil.rmtree

    def kill_on_aside(path, *a, **kw):
        if ".restore-previous" in str(path):
            # حذف جزئي ثم انقطاع: settings.json القديم ذهب من الجانبي
            (Path(path) / "settings.json").unlink(missing_ok=True)
            raise Kill()
        return real_rmtree(path, *a, **kw)

    monkeypatch.setattr(restore.shutil, "rmtree", kill_on_aside)
    with pytest.raises(Kill):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(restore.shutil, "rmtree", real_rmtree)
    assert (data / restore.IN_PROGRESS).exists()
    runtime.resume_writes()
    out = upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert out["result"] == "up_to_date"
    _assert_new_state(data)  # لا رجوع إلى قاعدة قديمة بلا إعداداتها


# ---------- 5-T3: الاسترداد يُستأنف ----------


def test_recovery_interrupted_midway_completes_on_the_next_start(live_store, monkeypatch):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_all_aside(data, aside, stage="placing")
    real_rename = os.rename
    calls = {"n": 0}

    def kill_second_rename(src, dst, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise Kill()
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", kill_second_rename)
    with pytest.raises(Kill):
        restore.recover_interrupted()
    monkeypatch.setattr(restore.os, "rename", real_rename)
    assert (data / restore.IN_PROGRESS).exists()  # العلامة تبقى حتى يكتمل الاسترداد
    out = upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert out["result"] == "up_to_date"
    _assert_old_state(data)


def test_locked_settings_during_recovery_stops_startup_then_completes_when_unlocked(
    live_store, monkeypatch
):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_all_aside(data, aside, stage="aside")
    real_rename = os.rename

    def locked_settings(src, dst, *a, **kw):
        if Path(src).name == "settings.json":
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", locked_settings)
    with pytest.raises(upgrade.UpgradeError):
        upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert (data / restore.IN_PROGRESS).exists()
    monkeypatch.setattr(restore.os, "rename", real_rename)
    out = upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert out["result"] == "up_to_date"
    _assert_old_state(data)  # لا متجر بلا إعدادات ولا وسائط


# ---------- 5-T4: ما لا مقابل له في الجانبي ----------


def test_rollback_removes_new_settings_and_media_when_the_old_state_had_none(
    live_store, monkeypatch
):
    data = live_store["data"]
    (data / "settings.json").unlink()
    shutil.rmtree(data / "media")
    real_move = shutil.move

    def kill_on_media(src, dst, *a, **kw):
        if Path(src).name == "media" and ".restore-staging" in str(src):
            real_move(src, dst, *a, **kw)
            raise Kill()  # الوسائط الجديدة وُضعت ثم انقطع التيار
        return real_move(src, dst, *a, **kw)

    monkeypatch.setattr(restore.shutil, "move", kill_on_media)
    with pytest.raises(Kill):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(restore.shutil, "move", real_move)
    runtime.resume_writes()
    assert restore.recover_interrupted() == "rolled_back"
    assert _rows(data / "store.db") == LIVE_ROWS
    assert not (data / "settings.json").exists() and not (data / "media").exists()
    assert not (data / restore.IN_PROGRESS).exists()


# ---------- 5-T5: المنفّذ غائب في المستعادة ----------


def test_restore_event_survives_a_performer_missing_from_the_restored_database(live_store):
    ghost = User(id=uuid.uuid4(), username="ghost", role_id="owner")  # غير محفوظ: ليس في القاعدة
    event = restore.restore_live(live_store["archive"], live_store["key"], performed_by=ghost)
    assert event.result == "restored" and event.performed_by_id is None
    assert RestoreEvent.objects.filter(pk=event.pk).exists()


# ---------- 5-T6: رسالة وضع الوسائط قصيرة ----------


def test_refused_media_placement_message_stays_short(live_store, monkeypatch):
    data = live_store["data"]
    real_rename = os.rename

    def locked_new_media(src, dst, *a, **kw):
        if Path(src).name == "media" and ".restore-staging" in str(src):
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", locked_new_media)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة") as info:
        restore.restore_live(live_store["archive"], live_store["key"])
    assert len(str(info.value)) < 600, len(str(info.value))
    _assert_old_state(data)
    assert runtime.accepting_writes()


# ---------- 5-T7: علامة قراءة بحرف بديل في المعرّف ----------


def test_reader_marker_with_a_lone_surrogate_in_backup_id_is_ignored(
    base, live_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    m = restore.inspect(Path(art.path))
    root = reader.reader_root("9" * 32)
    (root / "store.db").write_bytes(b"x")
    (root / reader.MARKER).write_text(
        f'{{"backup_id": "\\ud800{"9" * 31}", "store_id": "{m.store_id}", '
        '"last_sequence": 900, "created_at": "2099"}',
        encoding="utf-8",
    )
    assert reader.newer_imports(m) == []
    # مع علامة صالحة أحدث: الرد 409 يُرمَّز ويُرسل ولا يسقط بالعلامة المعطوبة
    good = reader.reader_root("8" * 32)
    (good / "store.db").write_bytes(b"x")
    (good / reader.MARKER).write_text(
        json.dumps(
            {
                "backup_id": "8" * 32,
                "store_id": m.store_id,
                "last_sequence": 900,
                "created_at": "2099",
            }
        ),
        encoding="utf-8",
    )
    r = _client(login=True).post(
        "/api/reader/open/", {"path": art.path, "phrase": PHRASE}, content_type="application/json"
    )
    assert r.status_code == 409 and r.json()["newer"]["backup_id"] == "8" * 32, r.content


# ---------- 5-T8: أخطاء القرص أثناء الفك المرحلي وحذف العلامة ----------


def test_disk_full_while_extracting_to_staging_is_a_backup_error(live_store, monkeypatch):
    data = live_store["data"]
    real_write = Path.write_bytes

    def enospc(self, data_, *a, **kw):
        if ".restore-staging" in str(self):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(self, data_, *a, **kw)

    monkeypatch.setattr(Path, "write_bytes", enospc)
    with pytest.raises(BackupError):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_old_state(data)
    assert runtime.accepting_writes()
    r = _client(login=True).post(
        "/api/restore/",
        {
            "path": str(live_store["archive"]),
            "phrase": PHRASE,
            "confirm_store_name": live_store["store"].name,
        },
        content_type="application/json",
    )
    assert r.status_code == 422, r.content


def test_failure_to_remove_the_marker_after_success_is_finished_at_next_start(
    live_store, monkeypatch
):
    data = live_store["data"]
    real_unlink = Path.unlink

    def deny_marker(self, *a, **kw):
        if self.name == restore.IN_PROGRESS:
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", deny_marker)
    event = restore.restore_live(live_store["archive"], live_store["key"])
    assert event.result == "restored"
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert (data / restore.IN_PROGRESS).exists()
    runtime.resume_writes()
    assert upgrade.migrate_with_safety(lambda: None, "9.9.9")["result"] == "up_to_date"
    _assert_new_state(data)


def test_restore_event_timestamp_is_recent(live_store):
    event = restore.restore_live(live_store["archive"], live_store["key"])
    assert (timezone.now() - event.performed_at).total_seconds() < 60
