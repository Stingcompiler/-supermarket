"""N-028 (إعادة المراجعة الثامنة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-X1/3-X2 ترحيل جديد `0004` يعيد حساب ما قُيِّد لكل بند مرتجع بحسب حقبته: الحقبة من `posted_at`
مقابل وقت تطبيق `0002` و`0003`، وما قبل `0002` بصيغتَي ذلك الزمن (لكل سطر وحده، أو تراكمية
بوحدة الشراء) لا بالأساسية؛
5-X1 اتصال دخيل يُغلق أثناء الرجوع لا يُضيع سجل القاعدة (السجل يعود قبل قاعدته)، وإن ضاع أعاد
التشغيل التالي القاعدة من نسخة الأمان بدل أن يفتحها ناقصة بصمت؛
5-X3 قراءة التسلسل تعيد None لا صفراً لملف معطوب أو قاعدة بلا جدول التسلسل؛
5-X4 لا استعادتان معاً.
"""

import datetime as dt
import errno
import importlib
import os
import shutil
import sqlite3
import threading
from decimal import Decimal
from pathlib import Path

import pytest
from django.apps import apps
from django.utils import timezone

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.catalog.models import ProductUnit, Unit
from backend.core import runtime
from backend.core.money import line_total, round_to_pound
from backend.inventory.models import MovementKind, StockBalance, StockMovement
from backend.ledger import payables
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from backend.services._tx import next_sequence
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart
from tests.test_n026 import _era_return, _prepare_seq
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import (
    MultiInjector,
    _assert_invariant,
    _classify,
    _count_ops,
    _install,
    _reset,
    _run,
    _startup,
)
from tests.test_review_n020 import _return
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db

LEGACY_AT = timezone.make_aware(dt.datetime(2026, 11, 1, 10, 0))
T2 = timezone.make_aware(dt.datetime(2026, 11, 2, 0, 0))  # تطبيق 0002 و0003 (قبل أي مرتجع حديث)


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


# ---------- محاكاة الحقب ----------


def _two_bag_lines(base, b_qty=2_000):
    lentils = base["lentils"]
    u1 = Unit.objects.create(code="b777", name_ar="كيس 777", name_en="bag")
    u2 = Unit.objects.create(code="b1250", name_ar="كيس 1250", name_en="bag")
    a_unit = ProductUnit.objects.create(product=lentils, unit=u1, factor_milli=777, sale_price=9)
    b_unit = ProductUnit.objects.create(product=lentils, unit=u2, factor_milli=1_250, sale_price=9)
    p = _purchase(base, [(lentils, a_unit, 2_400, 8_297), (lentils, b_unit, b_qty, 8_176)])
    P.post_purchase(base["users"]["owner"], p.id, "pur")
    a, b = list(p.lines.order_by("line_no"))
    assert (a.total, b.total) == (19_913, line_total(b_qty, 8_176))
    return p, a, b


def _legacy_return(base, p, rows, total, key):
    """مرتجع من حقبة ما قبل 0002: كميات بوحدة الشراء، والأساسية كما ملأها 0002 (لأسفل)، بلا قيمة
    لكل بند، معتمد في `LEGACY_AT`."""
    owner = base["users"]["owner"]
    ret = PurchaseReturn.objects.create(
        purchase=p,
        reason="قديم",
        created_by=owner,
        status="posted",
        number=f"PRT-L{key}",
        sequence=next_sequence(),
        posted_by=owner,
        posted_at=LEGACY_AT,
        total=total,
        idempotency_key=f"legacy-{key}",
    )
    for pl, q in rows:
        base_qty = q * pl.unit_factor_milli // 1000
        PurchaseReturnLine.objects.create(
            purchase_return=ret, purchase_line=pl, qty_milli=q, base_qty_milli=base_qty
        )
        bal = StockBalance.objects.get(product=pl.product)
        bal.qty_milli -= base_qty
        bal.save()
        StockMovement.objects.create(
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            product=pl.product,
            qty_milli=-base_qty,
            cost_milli=bal.avg_cost_milli,
            kind=MovementKind.PURCHASE_RETURN,
            document_type="purchase_return",
            document_id=ret.id,
            created_by=owner,
        )
    payables.add_entry(
        p.supplier,
        "purchase_return",
        -total,
        p.invoice_date,
        "purchase_return",
        ret.id,
        next_sequence(),
    )
    P._refresh_supplier(p.supplier)
    return ret


MIG_0004 = "backend.purchases.migrations.0004_purchase_return_line_amount_by_era"


def _cum_pu(pl, a, w):
    def cum(q):
        return round_to_pound(Decimal(pl.total) * q / pl.qty_milli)

    return cum(a + w) - cum(a)


def _recompute(t2, t3):
    return importlib.import_module(MIG_0004).recompute_amounts(apps, t2, t3)


def _amounts(ret):
    return {rl.purchase_line_id: rl.amount for rl in ret.lines.all()}


# ---------- 3-X1: تعادل الصيغتين في مرتجع من حقبة وحدة الشراء ----------


def test_pu_era_multi_line_return_is_filled_by_the_purchase_unit_formula_even_on_a_tie(base):
    p, a, b = _two_bag_lines(base)
    _legacy_return(base, p, [(a, 366)], _cum_pu(a, 0, 366), "1")
    _legacy_return(base, p, [(b, 1_449)], _cum_pu(b, 0, 1_449), "2")
    truth = {a.id: _cum_pu(a, 366, 2_034), b.id: _cum_pu(b, 1_449, 246)}
    assert truth == {a.id: 16_876, b.id: 2_011}
    ret = _legacy_return(base, p, [(a, 2_034), (b, 246)], sum(truth.values()), "3")
    _recompute(T2, T2)
    assert _amounts(ret) == truth  # لا [16,879، 2,008] بالصيغة الأساسية رغم تساوي المجموع
    rest = _return(base, b, 2_000 - 1_695, "rest")
    assert rest.result["total"] == 16_352 - 13_858
    assert outstanding(p.supplier_id) == 0
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    _ok()


# ---------- 3-X2: حقبة السطر الواحد (قبل 13a1675) ----------


def test_row_era_multi_line_return_is_filled_by_the_per_row_formula(base):
    # 2,300 × 8,176 → 18,804.8: التراكمي يختلف عن السطر الواحد عند النصف
    p, a, b = _two_bag_lines(base, b_qty=2_300)
    row = {a.id: line_total(2_400, 8_297), b.id: line_total(1_150, 8_176)}
    assert row == {a.id: 19_913, b.id: 9_402}
    ret = _legacy_return(base, p, [(a, 2_400), (b, 1_150)], sum(row.values()), "r")
    _recompute(T2, T2)
    assert _amounts(ret) == row  # لا الفرق كله على البند الأكبر المستنفد (19,916 فوق إجماليه)
    lines = ret.lines.select_related("purchase_line")
    assert all(rl.amount <= rl.purchase_line.total for rl in lines)
    rest = _return(base, b, 1_150, "rest")
    assert rest.result["total"] == 18_805 - 9_402
    assert outstanding(p.supplier_id) == 0


# ---------- الحقب الأخرى تبقى صحيحة، والمعتمد بالشيفرة الحالية لا يُمس ----------


def test_recompute_respects_eras_and_leaves_current_code_returns_alone(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 120_000), (sugar, carton, 1_000, 120_000)])
    P.post_purchase(owner, p.id, "pur")
    l1, l2 = list(p.lines.order_by("line_no"))
    mid = _era_return(base, p, [(l1, 12_000), (l2, 1_000)], 130_000, "m")  # حقبة الأساسية
    PurchaseReturn.objects.filter(pk=mid.pk).update(posted_at=T2 + dt.timedelta(hours=1))
    t3 = T2 + dt.timedelta(days=1)
    assert _recompute(T2, t3) == 1
    assert _amounts(mid) == {l1.id: 120_000, l2.id: 10_000}
    ret = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=owner)
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=l2, base_qty_milli=11_000)
    current = P.post_purchase_return(owner, ret.id, "cur")  # بعد 0003: قيمته من الاعتماد
    assert current.result["total"] == 110_000
    PurchaseReturnLine.objects.filter(purchase_return=ret).update(amount=1)  # لو مُسّ لظهر
    assert _recompute(T2, t3) == 0
    assert _amounts(ret) == {l2.id: 1}  # لم يُمس
    assert outstanding(p.supplier_id) == 0


def test_migration_reads_apply_times_from_django_migrations():
    mig = importlib.import_module(MIG_0004)
    t2 = mig.applied_at("0002_purchase_return_base_qty")
    t3 = mig.applied_at("0003_purchase_return_line_amount")
    assert t2 is not None and t3 is not None and t2 <= t3
    assert mig.applied_at("9999_not_a_migration") is None


# ---------- 5-X1: اتصال دخيل يُغلق أثناء الرجوع ----------


def _stray_opens_when_db_returns_closes_when_wal_returns(monkeypatch, live: Path):
    """يفتح القاعدة الحقيقية لحظة عودتها ويُغلق بعد عودة سجلها: بالترتيب القديم (القاعدة أولاً) يحذف
    السجل بمساره حين يُغلق."""
    wal = Path(str(live) + "-wal")
    real = restore._rename_only
    held: list = []

    def hook(src, dst, label):
        real(src, dst, label)
        if Path(dst) == live:
            c = sqlite3.connect(live)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("SELECT count(*) FROM sqlite_master").fetchall()
            held.append(c)
        elif Path(dst) == wal:
            for c in held:
                c.close()
            held.clear()

    monkeypatch.setattr(restore, "_rename_only", hook)
    return held


def test_stray_that_closes_during_the_rollback_cannot_delete_the_committed_wal(
    live_store, monkeypatch
):
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    held = _stray_opens_when_db_returns_closes_when_wal_returns(monkeypatch, live)
    real_replace = os.replace

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    with pytest.raises(BackupError):
        restore.restore_live(live_store["archive"], live_store["key"])
    for c in held:
        c.close()
    monkeypatch.setattr(restore.os, "replace", real_replace)
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"
    assert restore._last_sequence(live) == 43  # البيع الملتزم في السجل لم يضع


def test_startup_recovers_from_the_safety_copy_when_the_returned_database_lacks_its_commits(
    live_store, monkeypatch
):
    """العلامة تحمل آخر تسلسل ونسخة الأمان: إن عادت القاعدة بلا التزاماتها (سجل ضاع) أُعيدت من
    نسخة الأمان بدل أن تُفتح ناقصة بصمت."""
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    real_replace, real_rename = os.replace, os.rename

    def fail_placing_db(src, dst, *a, **kw):
        if Path(dst) == live:
            raise PermissionError(errno.EACCES, "store.db locked")
        return real_replace(src, dst, *a, **kw)

    def fail_db_back(src, dst, *a, **kw):
        if Path(dst) == live:
            raise PermissionError(errno.EACCES, "store.db still locked")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_db)
    monkeypatch.setattr(restore.os, "rename", fail_db_back)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(restore.os, "replace", real_replace)
    monkeypatch.setattr(restore.os, "rename", real_rename)
    aside = next(data.glob(".restore-previous-*"))
    (aside / "store.db-wal").unlink()  # السجل ضاع بفعل خارجي قبل إعادة التشغيل
    (aside / "store.db-shm").unlink(missing_ok=True)
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"  # من نسخة الأمان، بالصف الملتزم
    assert restore._last_sequence(live) == 43


# ---------- 5-X3 / 5-X4 ----------


def test_last_sequence_is_none_for_a_junk_file_or_a_database_without_the_table(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 10)
    assert restore._last_sequence(junk) is None
    bare = tmp_path / "bare.db"
    sqlite3.connect(bare).execute("CREATE TABLE t (x)").connection.close()
    assert restore._last_sequence(bare) is None
    assert restore._last_sequence(tmp_path / "missing.db") is None


def test_a_second_restore_while_one_is_running_is_refused_without_touching_anything(live_store):
    data = live_store["data"]
    assert restore._RESTORE_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(BackupError, match="استعادة أخرى"):
            restore.restore_live(live_store["archive"], live_store["key"])
    finally:
        restore._RESTORE_LOCK.release()
    assert runtime.accepting_writes() and not runtime.switching()
    assert not (data / ".restore-staging").exists()
    assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999)]


# ---------- مصفوفة: دخيل يفتح ويُغلق بعد كل إعادة تسمية، مع فشل عند كل عملية ----------


def test_stray_open_close_after_every_rename_plus_a_failure_at_every_op_never_loses_rows(
    live_store, monkeypatch
):
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    live = data / "store.db"
    pristine, old_rows = _prepare_seq(data)
    inj = MultiInjector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    real = restore._rename_only

    def rename_then_stray(src, dst, label):
        real(src, dst, label)
        try:  # اتصال من خيط آخر يفتح مسار القاعدة ثم يُغلق
            c = sqlite3.connect(live, timeout=0.1)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("SELECT count(*) FROM sqlite_master").fetchall()
            c.close()
        except sqlite3.Error:
            pass

    monkeypatch.setattr(restore, "_rename_only", rename_then_stray)
    lost = []
    for n in range(1, total + 1):
        _reset(data, pristine)
        result = _run(inj, archive, key, fail_at=n)
        if result == "killed":
            continue
        startup, final = _startup(data, old_rows)
        _assert_invariant(data, old_rows, startup, final, f"stray-after-renames fail@{n}")
        if final == "OLD" and restore._last_sequence(live) != 43:
            lost.append(n)
    assert lost == [], lost


def test_halt_message_says_when_rows_may_be_only_in_the_safety_copy(live_store, monkeypatch):
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    real_move_aside, real_replace = restore._move_aside, os.replace

    def wal_vanishes(src, aside_dir, name):
        if name == "store.db-wal":
            src.unlink()
            return None
        return real_move_aside(src, aside_dir, name)

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore, "_move_aside", wal_vanishes)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    with pytest.raises(BackupError, match="نسخة الأمان وحدها"):
        restore.restore_live(live_store["archive"], live_store["key"])
    shutil.rmtree(data / ".restore-staging", ignore_errors=True)


# ---------- النافذة تُغلق أولاً ثم تُنتظر الطلبات الجارية قراءةً وكتابةً ----------


def test_restore_closes_the_window_then_drains_inflight_reads_before_the_snapshot(
    live_store, monkeypatch
):
    seen = {}
    release = threading.Event()

    def inflight_read():
        runtime.begin_read()
        try:
            release.wait(5)
        finally:
            runtime.end_read()

    t = threading.Thread(target=inflight_read)
    real_snapshot = restore.snapshot_database

    def snapshot_spy(src, dst):
        seen["reads"] = runtime.reads_in_flight_elsewhere()
        seen["switching"] = runtime.switching()
        return real_snapshot(src, dst)

    monkeypatch.setattr(restore, "snapshot_database", snapshot_spy)
    monkeypatch.setattr(restore, "INFLIGHT_WAIT_S", 5.0)
    t.start()
    import time as _time

    _time.sleep(0.05)
    timer = threading.Timer(0.3, release.set)
    timer.start()
    restore.restore_live(live_store["archive"], live_store["key"])
    t.join()
    assert seen == {"reads": 0, "switching": True}  # اللقطة بعد انتهاء القراءة والنافذة مغلقة


def test_write_gate_counts_every_request_before_checking_the_flags(base):
    from django.http import JsonResponse
    from django.test import RequestFactory

    from backend.core.middleware import WriteGateMiddleware

    seen = []

    def get_response(request):
        seen.append((runtime.writes_in_flight(), runtime.reads_in_flight_elsewhere()))
        return JsonResponse({})

    gate = WriteGateMiddleware(get_response)
    rf = RequestFactory()
    gate(rf.get("/api/status/"))  # قراءة تُعدّ (في خيط آخر ترى الاستعادة واحدة)
    gate(rf.post("/api/suppliers/", data="{}", content_type="application/json"))
    assert seen == [(0, 0), (1, 0)]
    runtime.begin_switch()
    try:
        counted = {}

        def spy_response(request):  # لا يُستدعى: النافذة مغلقة
            counted["called"] = True
            return JsonResponse({})

        r = WriteGateMiddleware(spy_response)(rf.get("/api/status/"))
        assert r.status_code == 503 and "called" not in counted
    finally:
        runtime.end_switch()
    assert runtime.writes_in_flight() == 0 and runtime.reads_in_flight_elsewhere() == 0
