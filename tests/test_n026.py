"""N-026 (إعادة المراجعة السابعة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-W1 ترحيل 0003 يملأ مرتجعاً متعدد البنود من حقبة `254dff3` بالصيغة التي سُعِّر بها فعلاً؛
3-W2 «كل ما بقي بوحدة الشراء» يرد كل ما بقي ولو كبر فرق التقريب (لا قبول جزئي صامت)؛
3-W3 المردود المعروض لا يتجاوز المشترى أبداً؛
5-W1 دخيل يمسك القاعدة مع مشكلة رجوع أخرى: تُنقل القاعدة وسجلها إلى الجانبي ولا تضيع الصفوف؛
5-W2 فشل كتابة العلامة مع كتابة جارية لا ينقل القاعدة بلا علامة (لا متجر فارغ)؛
5-W4 خطأ في قراءة التسلسل لا يرد 500 ولا يفلت من الرجوع؛
5-W5 الاستعادة تنتظر طلبات الكتابة الجارية قبل لقطة الأمان.
"""

import errno
import importlib
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from django.apps import apps
from django.test import RequestFactory

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.core import runtime
from backend.core.middleware import WriteGateMiddleware
from backend.inventory.models import MovementKind, StockBalance, StockMovement
from backend.ledger import payables
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from backend.services._tx import next_sequence
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart, _return_base
from tests.test_n024 import _bag_purchase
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


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


# ---------- 3-W1: مرتجع متعدد البنود من حقبة 254dff3 ----------


def _era_return(base, p, entries, total, key):
    """مرتجع كما تركه اعتماد `254dff3` (مُسعَّر بالأساسية، بلا قيمة لكل بند): بنوده بالترتيب المعطى
    (بند الشراء، الكمية الأساسية)، وقيمته المقيَّدة `total`."""
    owner = base["users"]["owner"]
    ret = PurchaseReturn.objects.create(
        purchase=p,
        reason="حقبة وسطى",
        created_by=owner,
        status="posted",
        number=f"PRT-M{key}",
        sequence=next_sequence(),
        posted_by=owner,
        total=total,
        idempotency_key=f"mid-{key}",
    )
    for pl, base_qty in entries:
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            purchase_line=pl,
            qty_milli=base_qty * 1000 // pl.unit_factor_milli,
            base_qty_milli=base_qty,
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


def _fill_amounts():
    mig = importlib.import_module("backend.purchases.migrations.0003_purchase_return_line_amount")
    mig.fill_amounts(apps, None)


@pytest.mark.parametrize("piece_first", [False, True])
def test_migration_allocates_a_mid_era_multi_line_return_by_its_own_formula(base, piece_first):
    """بندان كلٌّ كرتونة 12 بـ120,000؛ مرتجع واحد: كرتونة الأول كاملة وعبوة من الثاني (130,000
    بالأساسية). كان الملء يقدّر بوحدة الشراء ويضع الفرق على البند ذي أصغر معرّف فيصير المستحق ±."""
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 120_000), (sugar, carton, 1_000, 120_000)])
    P.post_purchase(owner, p.id, "pur")
    l1, l2 = list(p.lines.order_by("line_no"))
    entries = [(l2, 1_000), (l1, 12_000)] if piece_first else [(l1, 12_000), (l2, 1_000)]
    ret = _era_return(base, p, entries, 130_000, "a")
    _fill_amounts()
    by_line = {rl.purchase_line_id: rl.amount for rl in ret.lines.all()}
    assert by_line == {l1.id: 120_000, l2.id: 10_000}, by_line
    rest = _return_base(base, l2, 11_000, "rest")
    assert rest.result["total"] == 110_000
    assert outstanding(p.supplier_id) == 0
    assert StockBalance.objects.get(product=sugar).qty_milli == 0
    _ok()


def test_migration_still_fills_a_pre_0002_multi_line_return_by_the_purchase_unit_formula(base):
    """مرتجع من حقبة ما قبل D-142: بندان بوحدة الشراء، قيمته بصيغة وحدة الشراء القديمة."""
    owner, lentils = base["users"]["owner"], base["lentils"]
    from backend.catalog.models import ProductUnit, Unit

    unit = Unit.objects.create(code="bag2", name_ar="كيس", name_en="bag")
    bag = ProductUnit.objects.create(product=lentils, unit=unit, factor_milli=333, sale_price=500)
    p = _purchase(base, [(lentils, bag, 3_000, 9_999), (lentils, bag, 3_000, 7_777)])
    P.post_purchase(owner, p.id, "pur")
    l1, l2 = list(p.lines.order_by("line_no"))
    # الصيغة القديمة: 1,501 من الأول = 15,008؛ 1,000 من الثاني = round(23,331/3) = 7,777 → 22,785
    ret = _era_return(base, p, [(l1, 1_501 * 333 // 1000), (l2, 1_000 * 333 // 1000)], 22_785, "o")
    ret.lines.filter(purchase_line=l1).update(qty_milli=1_501)
    ret.lines.filter(purchase_line=l2).update(qty_milli=1_000)
    _fill_amounts()
    by_line = {rl.purchase_line_id: rl.amount for rl in ret.lines.all()}
    assert by_line == {l1.id: 15_008, l2.id: 7_777}, by_line
    _return(base, l1, 1_499, "r1")
    _return(base, l2, 2_000, "r2")
    assert outstanding(p.supplier_id) == 0
    _ok()


# ---------- 3-W2 / 3-W3 ----------


def _dup_return(base, pl, rows, key):
    ret = PurchaseReturn.objects.create(
        purchase=pl.purchase, reason="x", created_by=base["users"]["owner"]
    )
    for kind, q in rows:
        if kind == "b":
            PurchaseReturnLine.objects.create(
                purchase_return=ret, purchase_line=pl, base_qty_milli=q
            )
        else:
            PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=q)
    return P.post_purchase_return(base["users"]["owner"], ret.id, key).result["total"]


def test_all_remaining_in_purchase_units_returns_everything_even_with_many_tiny_rows(base):
    p, pl = _bag_purchase(base, factor=333, qty=2_400, cost=9_999)  # 2.4 كيس = 799 غ
    total = _dup_return(base, pl, [("u", 6)] * 400, "dup")  # 400 × 6 milli = كل ما بقي بوحدة الشراء
    assert total == pl.total  # لا 12,014 من 23,998
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    assert outstanding(p.supplier_id) == 0
    _ok()


def test_displayed_returned_quantity_never_exceeds_the_bought_quantity(base):
    p, pl = _bag_purchase(base, factor=333, qty=3_000, cost=9_999)  # 3 أكياس = 999 غ
    for k in range(40):
        _return(base, pl, 6, f"t{k}")  # كل مرتجع غرام واحد يُعرض 0.006 كيس
    left = P.purchase_line_base_qty(pl) - P.purchase_returned(pl)[0]
    _dup_return(base, pl, [("b", left - 1), ("b", 1)], "exh")
    shown = sum(rl.qty_milli for rl in PurchaseReturnLine.objects.filter(purchase_line=pl))
    assert shown == 3_000  # لا 3,116
    assert all(rl.qty_milli >= 0 for rl in PurchaseReturnLine.objects.filter(purchase_line=pl))
    assert outstanding(p.supplier_id) == 0


# ---------- 5-W1 / 5-W2 / 5-W4: الاستعادة ----------


def _prepare_seq(data: Path):
    """كـ`_prepare(wal=True)` لكن الالتزام في السجل كتابة تجارية واقعية تمس التسلسل."""
    conn = sqlite3.connect(data / "store.db", isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("BEGIN")
    conn.execute("INSERT INTO sales_sale VALUES ('d', 7)")
    conn.execute("UPDATE core_sequence SET last = 43 WHERE scope = 'global'")
    conn.execute("COMMIT")
    pristine = data.parent / "pristine-seq"
    shutil.copytree(data, pristine)
    conn.close()
    _reset(data, pristine)
    return pristine, [("a", 4500), ("b", 1500), ("c", 999), ("d", 7)]


def _hold_real_db_after_wal_moves(monkeypatch, live: Path, held: list):
    real_rename = os.rename

    def hook(src, dst, *a, **kw):
        out = real_rename(src, dst, *a, **kw)
        if Path(src) == Path(str(live) + "-wal"):  # القاعدة الحقيقية في مكانها بلا سجلها
            c = sqlite3.connect(live)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("SELECT count(*) FROM sqlite_master").fetchall()
            held.append(c)
        return out

    monkeypatch.setattr(restore.os, "rename", hook)
    return real_rename


def test_holding_stray_with_another_rollback_problem_still_parks_the_database(
    live_store, monkeypatch
):
    """الدخيل الماسك مع مشكلة رجوع أخرى (إعادة الإعدادات تفشل): كان فحص التسلسل يُتخطّى فيبقى السجل
    في مكانه ويحذفه الدخيل حين يُغلق — التشغيل التالي بلا البيع الملتزم وبلا رسالة."""
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    held: list = []
    real_rename = _hold_real_db_after_wal_moves(monkeypatch, live, held)
    hook = os.rename
    settings_path = data / "settings.json"
    real_replace = os.replace

    def rename_with_settings_failure(src, dst, *a, **kw):
        if Path(dst) == settings_path:
            raise PermissionError(errno.EACCES, "settings.json locked")
        return hook(src, dst, *a, **kw)

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == settings_path:
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", rename_with_settings_failure)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    try:
        with pytest.raises(BackupError, match="أعد تشغيل") as exc:
            restore.restore_live(live_store["archive"], live_store["key"])
        assert "آخر التزاماتها" in str(exc.value)
        aside = next(data.glob(".restore-previous-*"))
        assert {p.name for p in aside.iterdir()} >= {"store.db", "store.db-wal", "settings.json"}
        assert not live.exists()
    finally:
        for c in held:
            c.close()  # إعادة التشغيل تُغلق الدخيل: لا سجل في مكانه يحذفه
    monkeypatch.setattr(restore.os, "rename", real_rename)
    monkeypatch.setattr(restore.os, "replace", real_replace)
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"
    assert restore.read_last_sequence(live) == 43


def test_marker_write_failure_with_a_sequence_mismatch_does_not_park_the_database(
    live_store, monkeypatch
):
    """كتابة العلامة تفشل والتسلسل بعد الرجوع يختلف (قراءة مضلّلة أو اتصال دخيل): لا شيء تحرّك،
    فالرجوع كامل ولا تُنقل القاعدة بلا علامة (كان التشغيل التالي يبدأ متجراً فارغاً والبيانات
    يتيمة)."""
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    real_write_text = Path.write_text

    def fail_marker(self, content, *a, **kw):
        if self.name == restore.IN_PROGRESS:
            raise OSError(errno.EIO, "marker write failed")
        return real_write_text(self, content, *a, **kw)

    real_read = restore.read_last_sequence
    calls = {"n": 0}

    def drifting(path):
        calls["n"] += 1
        return real_read(path) if calls["n"] == 1 else 0  # القراءة الثانية مضلّلة

    monkeypatch.setattr(Path, "write_text", fail_marker)
    monkeypatch.setattr(restore, "read_last_sequence", drifting)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(Path, "write_text", real_write_text)
    monkeypatch.setattr(restore, "read_last_sequence", real_read)
    assert live.exists() and runtime.accepting_writes() and not runtime.switching()
    assert not list(data.glob(".restore-previous-*/store.db"))
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"  # لا متجر فارغ


def test_stray_commit_before_the_marker_halts_but_keeps_the_database_home(live_store, monkeypatch):
    """كتابة دخيلة (خارج عدّاد الطلبات) بعد البصمة وقبل العلامة تغيّر القاعدة وتُفرغ سجلها بنقطة حفظ
    عند إغلاقها: توقف احترازي، لكن القاعدة في مكانها بكل صفوفها ولا تُنقل بلا علامة."""
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    real_write_text = Path.write_text

    def commit_then_fail_marker(self, content, *a, **kw):
        if self.name == restore.IN_PROGRESS:
            c = sqlite3.connect(live, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("INSERT INTO sales_sale VALUES ('e', 11)")
            c.execute("UPDATE core_sequence SET last = 44 WHERE scope = 'global'")
            c.close()
            raise OSError(errno.EIO, "marker write failed")
        return real_write_text(self, content, *a, **kw)

    monkeypatch.setattr(Path, "write_text", commit_then_fail_marker)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(Path, "write_text", real_write_text)
    assert live.exists() and not list(data.glob(".restore-previous-*/store.db"))
    assert _restart() == "up_to_date"
    assert _rows(live) == old_rows + [("e", 11)]  # لا متجر فارغ ولا صف ضائع


def test_sequence_read_errors_never_surface_as_500_or_escape_the_rollback(live_store, monkeypatch):
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    calls = {"n": 0}
    real = restore.read_last_sequence

    def flaky(path):
        if Path(path) != data / "store.db":  # قراءة تسلسل النسخة في الفك المرحلي ليست المقصودة
            return real(path)
        calls["n"] += 1
        if calls["n"] in failing:
            raise sqlite3.OperationalError("unable to open database file")
        return real(path)

    monkeypatch.setattr(restore, "read_last_sequence", flaky)
    failing = {1}  # قبل التبديل: لا 500، الاستعادة تكتمل بلا الفحص
    restore.restore_live(live_store["archive"], live_store["key"])
    assert _classify(data, old_rows) == "NEW" and not (data / ".restore-staging").exists()
    assert not runtime.switching()
    # بعد الرجوع: خطأ القراءة لا يفلت من المعالج؛ توقف قابل للاسترداد
    pristine = data.parent / "pristine-seq"
    _reset(data, pristine)
    calls["n"], failing = 0, {2}
    real_replace = os.replace

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    with pytest.raises(BackupError):
        restore.restore_live(live_store["archive"], live_store["key"])
    assert runtime.restart_required()
    monkeypatch.setattr(restore.os, "replace", real_replace)
    monkeypatch.setattr(restore, "read_last_sequence", real)
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"


# ---------- 5-W5: طلبات الكتابة الجارية ----------


def test_restore_waits_for_inflight_write_requests_before_the_safety_snapshot(
    live_store, monkeypatch
):
    data = live_store["data"]
    live = data / "store.db"
    _, old_rows = _prepare_seq(data)
    seen = {}

    def inflight_request():
        runtime.begin_write()
        try:
            time.sleep(0.4)
            c = sqlite3.connect(live, isolation_level=None)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("INSERT INTO sales_sale VALUES ('e', 11)")
            c.close()
        finally:
            runtime.end_write()

    t = threading.Thread(target=inflight_request)
    real_snapshot = restore.snapshot_database

    def snapshot_spy(src, dst):
        seen["inflight"] = runtime.writes_in_flight()
        seen["rows"] = _rows(src)
        return real_snapshot(src, dst)

    monkeypatch.setattr(restore, "snapshot_database", snapshot_spy)
    t.start()
    event = restore.restore_live(live_store["archive"], live_store["key"])
    t.join()
    assert seen["inflight"] == 0  # اللقطة بعد انتهاء الطلب الجاري
    assert ("e", 11) in seen["rows"]  # فالبيع الملتزم داخل نسخة الأمان
    assert ("e", 11) in _rows(Path(event.safety_copy_path))


def test_restore_gives_up_when_inflight_writes_do_not_finish(live_store, monkeypatch):
    monkeypatch.setattr(restore, "INFLIGHT_WAIT_S", 0.2)
    release = threading.Event()

    def stuck_request():  # في خيط آخر: طلب الاستعادة نفسه كتابة لا تنتظر نفسها
        runtime.begin_write()
        try:
            release.wait(5)
        finally:
            runtime.end_write()

    t = threading.Thread(target=stuck_request)
    t.start()
    time.sleep(0.05)
    try:
        with pytest.raises(BackupError, match="طلبات كتابة"):
            restore.restore_live(live_store["archive"], live_store["key"])
    finally:
        release.set()
        t.join()
    assert runtime.accepting_writes() and not runtime.switching()
    assert not (live_store["data"] / ".restore-staging").exists()


def test_the_restore_request_itself_does_not_wait_for_itself(live_store):
    runtime.begin_write()  # كما يفعل الوسيط لطلب POST /api/restore/
    try:
        assert runtime.writes_in_flight() == 1 and runtime.writes_in_flight_elsewhere() == 0
        restore.restore_live(live_store["archive"], live_store["key"])
    finally:
        runtime.end_write()


def test_write_gate_counts_write_requests_in_flight():
    seen = []

    def get_response(request):
        seen.append(runtime.writes_in_flight())
        from django.http import JsonResponse

        return JsonResponse({})

    gate = WriteGateMiddleware(get_response)
    rf = RequestFactory()
    gate(rf.post("/api/suppliers/", data="{}", content_type="application/json"))
    gate(rf.get("/api/status/"))
    assert seen == [1, 0]
    assert runtime.writes_in_flight() == 0


# ---------- مصفوفة: دخيل يمسك القاعدة الحقيقية مع فشل عند كل عملية تالية ----------


@pytest.mark.parametrize("window", ["after_wal", "after_db", "after_db_back"])
def test_holding_stray_plus_a_failure_at_every_later_op_never_loses_committed_rows(
    live_store, monkeypatch, window
):
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    live = data / "store.db"
    pristine, old_rows = _prepare_seq(data)
    inj = MultiInjector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    held: list = []
    real_move_aside, real_rename_only = restore._move_aside, restore._rename_only

    def stray():
        try:
            c = sqlite3.connect(live)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("SELECT count(*) FROM sqlite_master").fetchall()
            held.append(c)
        except sqlite3.Error:
            pass

    def move_then_stray(src, aside_dir, name):
        out = real_move_aside(src, aside_dir, name)
        if (window, name) in (("after_wal", "store.db-wal"), ("after_db", "store.db")):
            stray()
        return out

    def rename_then_stray(src, dst, label):
        real_rename_only(src, dst, label)
        if window == "after_db_back" and Path(dst) == live:  # القاعدة عادت وسجلها لم يعد بعد
            stray()

    monkeypatch.setattr(restore, "_move_aside", move_then_stray)
    monkeypatch.setattr(restore, "_rename_only", rename_then_stray)
    lost = []
    for n in range(1, total + 1):
        _reset(data, pristine)
        result = _run(inj, archive, key, fail_at=n)
        for c in held:
            c.close()
        held.clear()
        if result == "killed":
            continue
        startup, final = _startup(data, old_rows)
        _assert_invariant(data, old_rows, startup, final, f"{window} fail@{n}")
        if final == "OLD" and restore.read_last_sequence(live) != 43:
            lost.append(n)
    assert lost == [], lost
