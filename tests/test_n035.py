"""N-035 (إعادة المراجعة الحادية عشرة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-AA1 بند موزون معامله ليس من مضاعفات 1000 رُدّ كله بوحدة الشراء قبل 0002 (الأساسية ناقصة غرامات
التقريب): كان 0007 يعدّه مستنفداً؛ بقرار المالك (3-AB1) الغرامات بضاعة فالبند مفتوح وتوقّعات اختباره
الأول عُدِّلت بإذن كتابي (2026-11-07)؛
5-AA1 نسخة العلامة تُطابَق بالأصلية بعد الرجوع، ونسخة تقول «تم» والقاعدة غائبة لا تُتَّبع؛
5-AA2 مجلد جانبي لا يحوي إلا النسخة يُزال، ولا يُتَّبع إن كان اسمه أحدث؛
5-AA3 المجلد الحقيقي يُعرف بنسخته لا باسمه، ورسالة التوقف تسمّي كل المجلدات ولا تقترح حذف العلامة.
"""

import datetime as dt
import errno
import json
import os
from pathlib import Path

import pytest

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.core import upgrade
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturnLine
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart
from tests.test_n026 import _prepare_seq
from tests.test_n033 import (
    LEGACY_AT,
    _current,
    _exhaust,
    _legacy,
    _migrate,
    _two_weighed_lines,
    credited,
    full,
    returned,
    upgrade_db,  # noqa: F401 (fixture)
)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import OLD_ROWS, Kill
from tests.test_review_rr_fixes import _ok

pytestmark = pytest.mark.django_db


# ---------- 3-AA1 ----------


@pytest.mark.django_db(transaction=True)
def test_a_weighed_line_fully_returned_in_purchase_units_before_0002_is_exhausted(base, upgrade_db):
    """ستة أنصاف شوال 777 غ بوحدة الشراء قبل 0002: الأساسية 6 × 388 = 2,328 من 2,331 (0002 قرّب
    لأسفل) وقُيِّد الإجمالي كله. بقرار المالك (3-AB1، وإذنه 2026-11-07 بتعديل توقّعات هذا الاختبار)
    الغرامات الباقية بضاعة: ما قُيِّد لأ قيمة المردود منه بالصيغة الحالية، والفائض 46 على البند المفتوح
    الآخر، فبعد استنفاد ب يبقى المورد دائناً بقيمة 3 غ حتى تُرد فتُقيَّد 46. (كان يثبت قاعدة «الاستنفاد
    بوحدة الشراء» في 0007 المرفوضة.)"""
    p, a, b = _two_weighed_lines(base, [(777, 3_000, 12_000), (1_250, 2_000, 20_000)], "aa1")
    assert (a.total, b.total, full(a), full(b)) == (36_000, 40_000, 2_331, 2_500)
    for i in range(6):
        ret = _legacy(
            base, p, [(a, 388)], 6_000, {a: 6_000}, f"a{i}", LEGACY_AT + dt.timedelta(minutes=i)
        )
        PurchaseReturnLine.objects.filter(purchase_return=ret).update(qty_milli=500)  # نصف شوال
    _legacy(base, p, [(b, 625)], 10_000, {b: 10_000}, "b0", LEGACY_AT + dt.timedelta(minutes=9))
    assert returned(a) == 2_328
    _migrate()
    assert credited(a) == 35_954  # قيمة المردود بالصيغة الحالية؛ الفائض 46 على ب
    _exhaust(base, p, b, "xb")
    assert outstanding(p.supplier_id) == 46  # قيمة الغرامات الثلاثة الباقية في المخزون
    _, leftover = _current(base, p, [(a, "b", 3)], "xg")  # الغرامات بضاعة تُرد بقيمتها
    assert leftover["total"] == 46 and outstanding(p.supplier_id) == 0
    _ok()


@pytest.mark.django_db(transaction=True)
def test_a_partial_base_return_whose_shown_units_round_down_stays_open(base, upgrade_db):
    """الكمية المعروضة بوحدة الشراء تُقرَّب لأسفل (2,328 غ ← 2,996 من 3,000): هذا ليس استنفاداً
    بوحدة الشراء، فالبند يبقى مفتوحاً وتُقيَّد غراماته الباقية بقيمتها."""
    p, a, _b = _two_weighed_lines(base, [(777, 3_000, 12_000), (1_250, 2_000, 20_000)], "aa1b")
    _current(base, p, [(a, "b", 2_328)], "r1")
    assert PurchaseReturnLine.objects.get(purchase_line=a).qty_milli == 2_996
    _migrate()
    assert credited(a) == 35_954
    _, rest = _current(base, p, [(a, "b", 3)], "r2")
    assert rest["total"] == 46 and credited(a) == a.total


# ---------- 5-AA1 ----------


def _halt_with_copy_claiming_done(live_store):
    """فشل استبدال العلامة الأصلية عند «تم» (ملف ممسوك) ثم فشل إعادة القاعدة القديمة إلى مكانها:
    رجوع ناقص، الأصلية «وضع» والنسخة «تم»."""
    data = live_store["data"]
    live, marker = data / "store.db", data / restore.IN_PROGRESS
    real_replace, real_rename = os.replace, os.rename
    seen = {"main": 0}

    def rep(src, dst, *a, **kw):
        if Path(dst) == marker:
            seen["main"] += 1
            if seen["main"] == 3:
                raise PermissionError(errno.EACCES, "marker held")
        return real_replace(src, dst, *a, **kw)

    def ren(src, dst, *a, **kw):
        if Path(dst) == live and restore.ASIDE_NAME.match(Path(src).parent.name):
            raise PermissionError(errno.EACCES, "old db held")
        return real_rename(src, dst, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore.os, "replace", rep)
        mp.setattr(restore.os, "rename", ren)
        with pytest.raises(BackupError, match="أعد تشغيله"):
            restore.restore_live(live_store["archive"], live_store["key"])
    aside = next(data.glob(".restore-previous-*"))
    assert (aside / "store.db").exists() and not live.exists()
    assert json.loads(marker.read_text(encoding="utf-8"))["stage"] == "placing"
    return data, aside


def test_the_marker_copy_is_matched_to_the_marker_after_a_partial_rollback(live_store):
    data, aside = _halt_with_copy_claiming_done(live_store)
    copy = json.loads((aside / restore.MARKER_COPY).read_text(encoding="utf-8"))
    assert copy["stage"] == "placing"  # كانت «تم»
    (data / restore.IN_PROGRESS).write_bytes(b'{"aside": ".restore-prev')  # تلفت الأصلية
    assert _restart() == "up_to_date"
    assert _rows(data / "store.db") == OLD_ROWS  # كان: «قاعدة البيانات غائبة» والجانبي محذوف
    assert not list(data.glob(".restore-previous-*"))
    assert RestoreEvent.objects.count() == 0


def test_a_copy_saying_done_while_the_database_is_missing_is_not_followed(live_store):
    data = live_store["data"]
    live = data / "store.db"
    aside = data / ".restore-previous-20260101-000000"
    aside.mkdir()
    os.rename(live, aside / "store.db")
    copy = {"aside": aside.name, "started": "x", "stage": "done", "had": ["store.db"]}
    (aside / restore.MARKER_COPY).write_text(json.dumps(copy), encoding="utf-8")
    (data / restore.IN_PROGRESS).write_bytes(b"")
    with pytest.raises(upgrade.UpgradeError, match="غائبة"):
        _restart()
    assert (aside / "store.db").exists()  # لم يُحذف شيء
    assert (data / restore.IN_PROGRESS).exists()


# ---------- 5-AA2 ----------


def _kill_before_the_first_marker(live_store):
    real = restore._atomic_write_text

    def kill(data_dir, target, text):
        if target.name == restore.IN_PROGRESS:
            raise Kill("power cut between the copy and the marker")
        return real(data_dir, target, text)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore, "_atomic_write_text", kill)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])


def test_a_side_folder_holding_only_the_marker_copy_is_removed_at_the_next_start(live_store):
    data = live_store["data"]
    _kill_before_the_first_marker(live_store)
    asides = list(data.glob(".restore-previous-*"))
    assert len(asides) == 1 and [p.name for p in asides[0].iterdir()] == [restore.MARKER_COPY]
    assert not (data / restore.IN_PROGRESS).exists()
    assert _restart() == "up_to_date"
    assert not list(data.glob(".restore-previous-*"))  # كان يبقى إلى الأبد
    assert _rows(data / "store.db") == OLD_ROWS


def _kill_after_moving_the_wal_aside(live_store):
    real_move = restore._move_aside

    def kill_before_db(src, aside_dir, name):
        if name == "store.db":
            raise Kill("power cut before moving the database aside")
        return real_move(src, aside_dir, name)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore, "_move_aside", kill_before_db)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])


def test_a_stale_copy_only_folder_with_a_newer_name_is_not_followed(live_store):
    """بقية من استعادة قُطعت بين النسخة والعلامة واسمها أحدث (ساعة متقدمة)؛ ثم استعادة قُطعت بعد
    تنحية السجل وتلفت علامتها: كان يُتَّبع المجلد الأحدث اسماً فيبقى السجل في الحقيقي ويعمل
    التطبيق بلا آخر بيع."""
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    stale = data / ".restore-previous-20991231-000000"
    stale.mkdir()
    (stale / restore.MARKER_COPY).write_text(
        json.dumps({"aside": stale.name, "started": "x", "stage": "aside", "had": ["store.db"]}),
        encoding="utf-8",
    )
    _kill_after_moving_the_wal_aside(live_store)
    (data / restore.IN_PROGRESS).write_bytes(b"")
    assert _restart() == "up_to_date"
    assert _rows(data / "store.db") == old_rows  # السجل عاد مع قاعدته
    assert restore._last_sequence(data / "store.db") == 43
    assert not stale.exists()
    assert not list(data.glob(".restore-previous-*"))


# ---------- 5-AA3 ----------


def test_a_leftover_folder_with_a_newer_name_and_no_copy_does_not_hide_the_real_one(live_store):
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    stale = data / ".restore-previous-20991231-000000"
    stale.mkdir()
    (stale / "settings.json").write_text('{"old": "leftover"}', encoding="utf-8")
    _kill_after_moving_the_wal_aside(live_store)
    (data / restore.IN_PROGRESS).write_bytes(b"")
    assert _restart() == "up_to_date"  # كان يتوقف برسالة تسمّي المجلد الخطأ
    assert _rows(data / "store.db") == old_rows
    assert (stale / "settings.json").exists()  # البقية القديمة لا تُمس


def test_without_a_readable_copy_the_stop_names_every_folder_and_does_not_suggest_deleting(
    live_store,
):
    data = live_store["data"]
    _prepare_seq(data)
    stale = data / ".restore-previous-20991231-000000"
    stale.mkdir()
    (stale / "settings.json").write_text('{"old": "leftover"}', encoding="utf-8")
    _kill_after_moving_the_wal_aside(live_store)
    real = next(p for p in data.glob(".restore-previous-*") if p != stale)
    (real / restore.MARKER_COPY).unlink()
    (data / restore.IN_PROGRESS).write_bytes(b"")
    with pytest.raises(upgrade.UpgradeError) as info:
        _restart()
    msg = str(info.value)
    assert stale.name in msg and real.name in msg
    assert "احذف" not in msg
    assert (real / "store.db-wal").exists()  # لا شيء مُس
