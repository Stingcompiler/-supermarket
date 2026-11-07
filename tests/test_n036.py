"""N-036 (إعادة المراجعة الثانية عشرة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-AB1 (قرار المالك: غرامات التقريب الباقية في المخزون بضاعة) ترحيل 0008 يعيد قاعدة 0006: البند
مفتوح حتى تُرد أساسيته كلها، ورصيد المورد بعد الترحيل = قيمة ما بقي في المخزون. (مرحلة «فرق البند
الواحد على بنده» في 0008 رُفضت في إعادة المراجعة 13 وأُزيلت بترحيل 0009؛ توقّعات الاختبار الثاني
عُدِّلت بإذن كتابي 2026-11-07.)
5-AB1 جانبي لا يحوي إلا نسخة العلامة يُقرأ قبل أن يُزال: النسخة قد تكون السجل الوحيد لنسخة الأمان
وآخر تسلسل بعد رجوع أعاد كل شيء والقاعدة بلا آخر التزاماتها؛
5-AB2 النسخة تُطابَق بالأصلية قبل أول نقل في الرجوع وفي الاسترداد، لا في آخره.
"""

import datetime as dt
import errno
import json
import os
from pathlib import Path

import pytest

from backend.backup import restore
from backend.backup.models import RestoreEvent
from backend.backup.snapshot import snapshot_database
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
    returned,
    upgrade_db,  # noqa: F401 (fixture)
)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import Kill, _reset
from tests.test_review_rr_fixes import _ok

pytestmark = pytest.mark.django_db


# ---------- 3-AB1 ----------


def _amounts_by_id():
    return {rl.id: rl.amount for rl in PurchaseReturnLine.objects.all()}


@pytest.mark.django_db(transaction=True)
def test_rounding_grams_left_in_stock_stay_owed_after_the_upgrade(base, upgrade_db):
    """كل المرتجعات بالشيفرة الحالية: نصف شوال مرتين بوحدة الشراء ثم 777 غ بالأساسية عبر API؛
    المعروض بوحدة الشراء يبلغ كمية البند (2,000) والأساسية 1,553 من 1,554. 0007 كان يعدّ البند
    مستنفداً فيغيّر سطرين ويقيّد إجماليه والغرام في المخزون، ثم يرد الغرام بصفر."""
    p, a, b = _two_weighed_lines(base, [(777, 2_000, 50_000), (1_000, 2_000, 1_000)], "ab1")
    assert (a.total, b.total) == (100_000, 2_000)
    _current(base, p, [(a, "u", 500)], "r1")
    _current(base, p, [(a, "u", 500)], "r2")
    _current(base, p, [(a, "b", 777), (b, "u", 500)], "r3")
    assert returned(a) == 1_553 and credited(a) == 99_936
    before = _amounts_by_id()
    _migrate()
    assert _amounts_by_id() == before  # ما اعتُمد كله بالشيفرة الحالية لا يُمس
    _exhaust(base, p, b, "xb")
    assert outstanding(p.supplier_id) == 64  # قيمة الغرام الباقي في المخزون؛ كان صفراً
    _, gram = _current(base, p, [(a, "b", 1)], "xg")
    assert gram["total"] == 64 and outstanding(p.supplier_id) == 0
    assert credited(a) == a.total
    _ok()


@pytest.mark.django_db(transaction=True)
def test_legacy_over_credit_from_single_line_returns_lands_on_their_own_line(base, upgrade_db):
    """ستة أنصاف شوال قبل 0002 قُيِّد عنها الإجمالي كله (36,000) والأساسية 2,328 من 2,331 (قيمتها
    35,954). بقرار المالك (3-AB1، وإذنه 2026-11-07 بتعديل توقّعات هذا الاختبار) الفائض 46 يُحمل على
    البند المفتوح الآخر كما في 0006 فيُقصّ من مرتجعه التالي، وما قُيِّد لا يتغيّر؛ بعد استنفاد ب يبقى
    المورد دائناً بقيمة 3 غ حتى تُرد فتُقيَّد 46. (كان يثبت المرحلة الأولى في 0008 التي أدخلت 3-AC1.)"""
    p, a, b = _two_weighed_lines(base, [(777, 3_000, 12_000), (1_250, 2_000, 20_000)], "ab1b")
    for i in range(6):
        at = LEGACY_AT + dt.timedelta(minutes=i)
        ret = _legacy(base, p, [(a, 388)], 6_000, {a: 6_000}, f"a{i}", at)
        PurchaseReturnLine.objects.filter(purchase_return=ret).update(qty_milli=500)
    _legacy(base, p, [(b, 625)], 10_000, {b: 10_000}, "b0", LEGACY_AT + dt.timedelta(minutes=9))
    _migrate()
    assert (credited(a), credited(b)) == (35_954, 10_046)  # الفائض على البند المفتوح الآخر
    assert outstanding(p.supplier_id) == 30_000  # ما قُيِّد لا يتغيّر بالترحيل
    _exhaust(base, p, b, "xb")
    assert outstanding(p.supplier_id) == 46  # قيمة الغرامات الثلاثة الباقية من أ
    _, leftover = _current(base, p, [(a, "b", 3)], "xg")
    assert leftover["total"] == 46 and outstanding(p.supplier_id) == 0


# ---------- 5-AB1 ----------


def test_a_copy_only_side_folder_is_read_before_it_is_removed(live_store):
    """رجوع أعاد كل شيء لكن القاعدة بلا آخر التزاماتها (سجل WAL ضاع، 5-X1)، والعلامة باقية ومجلدها
    الجانبي لا يحوي إلا النسخة التي تحمل موضع نسخة الأمان وآخر تسلسل؛ ثم تلفت الأصلية. كان المجلد
    يُحذف على أنه بقية قبل قراءة نسخته فيعمل التطبيق بلا آخر بيع بصمت."""
    data = live_store["data"]
    pristine, old_rows = _prepare_seq(data)  # الصف d في السجل وحده، التسلسل 43
    _reset(data, pristine)
    live = data / "store.db"
    safety = data / "backups" / "safety-before-restore-20261106-120000.db"
    safety.parent.mkdir(exist_ok=True)
    snapshot_database(live, safety)
    for suffix in ("-wal", "-shm"):
        live.with_name("store.db" + suffix).unlink(missing_ok=True)  # السجل ضاع
    assert restore._last_sequence(live) == 42
    aside = data / ".restore-previous-20261106-120000"
    aside.mkdir()
    text = json.dumps(
        {
            "aside": aside.name,
            "started": "20261106-120000",
            "stage": "placing",
            "had": ["store.db", "store.db-wal", "store.db-shm", "settings.json", "media"],
            "seq": 43,
            "safety": str(safety),
        }
    )
    (aside / restore.MARKER_COPY).write_text(text, encoding="utf-8")
    (data / restore.IN_PROGRESS).write_bytes(b'{"aside": ".restore-prev')  # تلفت الأصلية
    assert _restart() == "up_to_date"
    assert _rows(live) == old_rows  # أُعيد من نسخة الأمان؛ كان يبقى بلا d
    assert restore._last_sequence(live) == 43
    assert not list(data.glob(".restore-previous-*"))
    assert not (data / restore.IN_PROGRESS).exists()


# ---------- 5-AB2 ----------


def _marker_stage(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))["stage"]


def test_the_copy_is_matched_before_the_first_move_of_an_in_process_rollback(live_store):
    """فشل استبدال العلامة الأصلية عند «تم» (قفل)، فالرجوع يبدأ والنسخة تقول «تم»؛ انقطاع بعد عودة
    القاعدة وقبل عودة سجلها؛ ثم تلفت الأصلية. كانت النسخة تُطابَق في آخر الرجوع فقط، فيحذف التشغيل
    التالي الجانبي وفيه السجل ويسجّل استعادة لم تحدث."""
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    live, marker = data / "store.db", data / restore.IN_PROGRESS
    wal = data / "store.db-wal"
    real_replace, real_rename = os.replace, os.rename
    seen = {"main": 0}

    def rep(src, dst, *a, **kw):
        if Path(dst) == marker:
            seen["main"] += 1
            if seen["main"] == 3:  # كتابة «تم» الأصلية
                raise PermissionError(errno.EACCES, "marker held")
        return real_replace(src, dst, *a, **kw)

    def ren(src, dst, *a, **kw):
        if Path(dst) == wal and restore.ASIDE_NAME.match(Path(src).parent.name):
            raise Kill("power cut before the WAL goes back")
        return real_rename(src, dst, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore.os, "replace", rep)
        mp.setattr(restore.os, "rename", ren)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])
    aside = next(data.glob(".restore-previous-*"))
    assert live.exists() and (aside / "store.db-wal").exists()
    assert _marker_stage(marker) == "placing"
    assert _marker_stage(aside / restore.MARKER_COPY) == "placing"  # كانت «تم»
    marker.write_bytes(b'{"aside": ".restore-prev')
    assert _restart() == "up_to_date"
    assert _rows(live) == old_rows  # السجل عاد مع قاعدته؛ كان يُحذف
    assert restore._last_sequence(live) == 43
    assert RestoreEvent.objects.count() == 0  # لا استعادة مسجَّلة لم تحدث
    assert not list(data.glob(".restore-previous-*"))


def test_startup_recovery_matches_the_copy_before_moving_anything_back(live_store):
    """الأصلية «وضع» والنسخة «تم» (لم تُطابَق في العملية السابقة)؛ الاسترداد يُقطع عند أول نقل؛
    ثم تلفت الأصلية. الاسترداد يطابق النسخة قبل أن ينقل شيئاً."""
    data = live_store["data"]
    pristine, old_rows = _prepare_seq(data)
    _reset(data, pristine)
    live = data / "store.db"
    aside = data / ".restore-previous-20261106-120000"
    aside.mkdir()
    for name in ("store.db-wal", "store.db-shm", "store.db"):
        os.rename(data / name, aside / name)
    (live).write_bytes(b"")  # ما في مكان القاعدة ليس القديمة (قاعدة دخيلة)
    base_marker = {
        "aside": aside.name,
        "started": "20261106-120000",
        "had": ["store.db", "store.db-wal", "store.db-shm", "settings.json", "media"],
        "seq": 43,
    }
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({**base_marker, "stage": "placing"}), encoding="utf-8"
    )
    (aside / restore.MARKER_COPY).write_text(
        json.dumps({**base_marker, "stage": "done"}), encoding="utf-8"
    )
    real_rename = os.rename

    def kill_first_move(src, dst, *a, **kw):
        if restore.ASIDE_NAME.match(Path(src).parent.name):
            raise Kill("power cut at the first move back")
        return real_rename(src, dst, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore.os, "rename", kill_first_move)
        with pytest.raises(Kill):
            _restart()
    assert _marker_stage(aside / restore.MARKER_COPY) == "placing"  # طُوبقت قبل أي نقل
    (data / restore.IN_PROGRESS).write_bytes(b"")
    assert _restart() == "up_to_date"
    assert _rows(live) == old_rows
    assert restore._last_sequence(live) == 43
    assert RestoreEvent.objects.count() == 0
