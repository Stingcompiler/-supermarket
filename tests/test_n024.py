"""N-024 (إعادة المراجعة السادسة لبوابتَي 3 و5، 2026-11-05). كُتبت لتفشل قبل الإصلاح.

3-V1 مرتجعات شراء اعتُمدت قبل ترحيل الوحدة الأساسية لا تقيّد للمورد فوق البند؛
3-V2 مرتجع يجمع كمية أساسية وكمية «كل ما بقي» بوحدة الشراء يُرفض لا يُقصّ؛
3-V3 الكمية المعروضة بوحدة الشراء لا تتجاوز المشترى ويبلغه عند الاستنفاد؛
5-V1 رجوع ناقص لا يترك سجل WAL القاعدة القديمة بجوار ملف ليس قاعدتها؛
5-V2 اتصال دخيل أثناء التنحية لا يحذف السجل، وكل ما نُحّي يُتحقق من عودته؛
5-V3 حدث الاستعادة يُسجَّل ولو فشل الترحيل بعد الاسترداد؛
5-V4 لا حدث «restored» لرجوع كامل؛ 5-V5 علامة معطوبة لا توقف التشغيل.
"""

import errno
import importlib
import json
import os
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import connections

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.catalog.models import ProductUnit, Unit
from backend.core import runtime, upgrade
from backend.core.money import round_to_pound
from backend.inventory.models import MovementKind, StockBalance, StockMovement
from backend.ledger import payables
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from backend.services._tx import next_sequence
from backend.services.exceptions import InvalidDocument
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _carton_purchase, _restart, _return_base, _sack_purchase
from tests.test_n023 import _client, _send
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import _classify, _prepare, _reset
from tests.test_review_n018 import LIVE_ROWS
from tests.test_review_n020 import Kill, _assert_old_state, _return
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


# ---------- 3-V1: مرتجعات معتمدة قبل الترحيل ----------


def _legacy_amount(pl, already_pu, qty_pu) -> int:
    """صيغة ما قبل D-142: تراكمية بوحدة الشراء."""

    def cum(q):
        return round_to_pound(Decimal(pl.total) * q / pl.qty_milli)

    return cum(already_pu + qty_pu) - cum(already_pu)


def _legacy_return(base, pl, qty_pu, key):
    """مرتجع كما تركه الاعتماد قبل D-142 ثم ملأه ترحيل 0002: قيمة بوحدة الشراء، وكمية أساسية
    مقرَّبة لأسفل، وحركة مخزون بها، وقيد دائن على المورد بالقيمة القديمة."""
    owner = base["users"]["owner"]
    already_pu = (
        PurchaseReturnLine.objects.filter(
            purchase_line=pl, purchase_return__status="posted"
        ).aggregate(s=__import__("django.db.models", fromlist=["Sum"]).Sum("qty_milli"))["s"]
        or 0
    )
    amount = _legacy_amount(pl, already_pu, qty_pu)
    base_qty = qty_pu * pl.unit_factor_milli // 1000
    ret = PurchaseReturn.objects.create(
        purchase=pl.purchase,
        reason="قديم",
        created_by=owner,
        status="posted",
        number=f"PRT-L{key}",
        sequence=next_sequence(),
        posted_by=owner,
        total=amount,
        idempotency_key=f"legacy-{key}",
    )
    PurchaseReturnLine.objects.create(
        purchase_return=ret,
        purchase_line=pl,
        qty_milli=qty_pu,
        base_qty_milli=base_qty,
        amount=amount,  # كما يملؤه ترحيل 0003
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
        pl.purchase.supplier,
        "purchase_return",
        -amount,
        pl.purchase.invoice_date,
        "purchase_return",
        ret.id,
        next_sequence(),
    )
    P._refresh_supplier(pl.purchase.supplier)
    return ret


def _bag_purchase(base, factor=333, qty=3_000, cost=9_999):
    lentils = base["lentils"]
    unit = Unit.objects.create(code="bag", name_ar="كيس", name_en="bag")
    bag = ProductUnit.objects.create(
        product=lentils, unit=unit, factor_milli=factor, sale_price=500
    )
    p = _purchase(base, [(lentils, bag, qty, cost)])
    P.post_purchase(base["users"]["owner"], p.id, "pur")
    return p, p.lines.get()


def test_legacy_partial_return_then_the_rest_sums_exactly_to_the_line(base):
    p, pl = _bag_purchase(base)  # 3 أكياس × 333 غ بـ9,999: البند 29,997
    legacy = _legacy_return(base, pl, 1_501, "a")
    assert legacy.total == 15_008
    res = _return(base, pl, 1_499, "rest")  # الباقي بوحدة الشراء كما تعرضه الواجهة
    assert res.result["total"] == 29_997 - 15_008  # لا 15,014
    assert outstanding(p.supplier_id) == 0
    p.supplier.refresh_from_db()
    assert p.supplier.payable_balance == 0
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    _ok()


def test_legacy_fully_returned_line_with_a_stray_gram_credits_nothing_more(base):
    p, pl = _sack_purchase(base)  # شوال 2.5 كجم بـ5,000
    for i, q in enumerate([333, 333, 334]):  # الصيغة القديمة تركت غراماً في المخزون
        _legacy_return(base, pl, q, str(i))
    assert outstanding(p.supplier_id) == 0
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 1
    res = _return_base(base, pl, 1, "gram")
    assert res.result["total"] == 0  # لا جنيه فوق البند
    assert outstanding(p.supplier_id) == 0
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    _ok()


def test_migration_backfills_the_legacy_amounts_per_line(base):
    p, pl = _bag_purchase(base)
    a = _legacy_return(base, pl, 1_501, "a")
    b = _legacy_return(base, pl, 1_000, "b")
    PurchaseReturnLine.objects.update(amount=0)
    mig = importlib.import_module("backend.purchases.migrations.0003_purchase_return_line_amount")
    from django.apps import apps

    mig.fill_amounts(apps, None)
    assert a.lines.get().amount == 15_008
    assert b.lines.get().amount == b.total == _legacy_amount(pl, 1_501, 1_000)


# ---------- 3-V2: لا قصّ صامت ----------


def test_base_plus_all_remaining_purchase_units_is_refused_not_trimmed(base):
    p, pl = _carton_purchase(base, 12_000)
    ret = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=base["users"]["owner"])
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, base_qty_milli=5_000)
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=1_000)
    with pytest.raises(InvalidDocument, match="تتجاوز"):  # 17 عبوة من بند فيه 12
        P.post_purchase_return(base["users"]["owner"], ret.id, "trim")
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 12_000
    c = _client()
    r = _send(
        c,
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": str(p.id),
            "reason": "x",
            "lines": [
                {"purchase_line_id": str(pl.id), "base_qty_milli": 5_000},
                {"purchase_line_id": str(pl.id), "qty_milli": 1_000},
            ],
        },
    )
    assert r.status_code == 400, r.content
    assert PurchaseReturn.objects.filter(status="draft").exclude(pk=ret.pk).count() == 0
    # الجمع المشروع يبقى مقبولاً: 5 عبوات بالأساسية + ربع كرتونة (3 عبوات)
    r = _send(
        c,
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": str(p.id),
            "reason": "x",
            "lines": [
                {"purchase_line_id": str(pl.id), "base_qty_milli": 5_000},
                {"purchase_line_id": str(pl.id), "qty_milli": 250},
            ],
        },
    )
    assert r.status_code == 201, r.content
    assert r.json()["total"] == 8_000


# ---------- 3-V3: الكمية المعروضة بوحدة الشراء ----------


def test_displayed_purchase_unit_quantities_reach_the_bought_quantity_on_exhaustion(base):
    p, pl = _bag_purchase(base, factor=7_919, qty=3_000, cost=10_000)  # 3 وحدات = 23,757 غ
    _return_base(base, pl, 7_920, "one")
    _return_base(base, pl, 23_757 - 7_920, "rest")
    lines = PurchaseReturnLine.objects.order_by("purchase_return__sequence")
    shown = [rl.qty_milli for rl in lines]
    assert sum(shown) == 3_000 and shown[0] == 1_000  # لا 2,999 ولا أكثر من المشترى
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    assert outstanding(p.supplier_id) == 0


def test_a_typed_purchase_unit_quantity_next_to_a_base_quantity_is_ignored(base):
    p, pl = _carton_purchase(base, 12_000)
    ret = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=base["users"]["owner"])
    rl = PurchaseReturnLine.objects.create(
        purchase_return=ret, purchase_line=pl, base_qty_milli=5_000, qty_milli=1_000
    )
    P.post_purchase_return(base["users"]["owner"], ret.id, "typed")
    rl.refresh_from_db()
    assert rl.qty_milli == 416  # 5 عبوات من 12 = 0.416 كرتونة (لأسفل)، لا الكرتونة المكتوبة


# ---------- 5-V1: لا سجل WAL بجوار ما ليس قاعدته ----------


def _external_open(db: Path) -> None:
    """أداة خارجية أو مشغّل قديم يفتح القاعدة بعد التوقف: اتصال WAL ونقطة حفظ."""
    conn = sqlite3.connect(db, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


def test_halted_rollback_keeps_the_wal_with_its_database_in_the_side_folder(
    live_store, monkeypatch
):
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)
    live = data / "store.db"
    wal = Path(str(live) + "-wal")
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
    # السجل مع قاعدته في الجانبي؛ لا قاعدة ولا سجل في مكانهما يفتحهما أحد قبل إعادة التشغيل
    assert (aside / "store.db").exists() and (aside / "store.db-wal").exists()
    assert not wal.exists() and not live.exists()
    _external_open(live)  # ما كان يدمج السجل القديم في نسخة الأمان
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"  # الصف الملتزم في السجل عاد مع قاعدته


# ---------- 5-V2: اتصال دخيل أثناء التنحية ----------


def test_stray_connection_after_the_database_moves_cannot_delete_its_wal(live_store, monkeypatch):
    """(حُوِّل من كشف إلى منع بإذن المالك، DECISIONS ج 2026-11-06.) السجل يُنحّى قبل القاعدة (D-145)،
    فاتصال دخيل يفتح المسار الغائب لا يجد سجلاً يحذفه؛ الرجوع يكتمل والصف الملتزم باقٍ."""
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)
    live = data / "store.db"
    real_rename, real_replace = os.rename, os.replace

    def stray_after_db_moves(src, dst, *a, **kw):
        out = real_rename(src, dst, *a, **kw)
        if Path(src) == live:  # اتصال من خيط آخر يفتح المسار الغائب فينشئ قاعدة فارغة
            conn = sqlite3.connect(live)
            conn.execute("PRAGMA user_version")  # الفتح الفعلي: SQLite يعيد ضبط سجل لا يطابق
            conn.close()
        return out

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", stray_after_db_moves)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    assert runtime.accepting_writes() and not runtime.switching()
    assert not (data / restore.IN_PROGRESS).exists()
    assert _classify(data, old_rows) == "OLD"  # الصف الملتزم في السجل لم يمسه الاتصال الدخيل


def test_rollback_that_cannot_put_every_moved_item_back_halts_instead_of_claiming_success(
    live_store, monkeypatch
):
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)
    real_move_aside, real_replace = restore._move_aside, os.replace

    def wal_vanishes(src, aside_dir, name):
        if name == "store.db-wal":  # حُذف من تحت أيدينا بين الفحص والنقل
            src.unlink()
            return None
        return real_move_aside(src, aside_dir, name)

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore, "_move_aside", wal_vanishes)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    with pytest.raises(BackupError, match="نسخة الأمان") as exc:
        restore.restore_live(live_store["archive"], live_store["key"])
    assert "store.db-wal" in str(exc.value)
    assert runtime.restart_required() and not runtime.accepting_writes()
    assert (data / restore.IN_PROGRESS).exists()


# ---------- 5-V3/5-V4/5-V5: حدث الاستعادة ----------


def _kill_after_done(live_store, monkeypatch, performed_by=None):
    data = live_store["data"]
    real_rmtree = shutil.rmtree

    def kill_on_staging_cleanup(path, *a, **kw):
        if Path(path) == data / ".restore-staging":
            raise Kill()
        return real_rmtree(path, *a, **kw)

    monkeypatch.setattr(restore.shutil, "rmtree", kill_on_staging_cleanup)
    with pytest.raises(Kill):
        restore.restore_live(live_store["archive"], live_store["key"], performed_by=performed_by)
    monkeypatch.setattr(restore.shutil, "rmtree", real_rmtree)


def test_pending_event_survives_a_failed_migration_after_recovery(live_store, monkeypatch):
    _kill_after_done(live_store, monkeypatch)
    runtime.end_switch()
    runtime.resume_writes()
    connections.close_all()
    monkeypatch.setattr(upgrade, "pending_migrations", lambda: ["0099_future"])
    monkeypatch.setattr(upgrade, "_has_data", lambda db: True)

    def failing_migrate():
        raise RuntimeError("migration blew up")

    with pytest.raises(upgrade.UpgradeError):
        upgrade.migrate_with_safety(failing_migrate, "9.9.9")
    assert RestoreEvent.objects.count() == 0  # لم يُسجَّل بعد: الترحيل فشل
    restore._PENDING_EVENTS.clear()  # عملية جديدة: لا شيء في الذاكرة
    monkeypatch.undo()
    monkeypatch.setenv("RAF_DATA_DIR", str(live_store["data"]))
    assert _restart() == "up_to_date"  # التشغيل التالي يسجّله
    assert RestoreEvent.objects.count() == 1
    assert not (live_store["data"] / restore.IN_PROGRESS).exists()


def test_done_marker_left_after_a_full_rollback_does_not_record_a_restore(live_store, monkeypatch):
    data = live_store["data"]
    real_write_text, real_unlink = Path.write_text, Path.unlink

    def write_then_fail_close(self, content, *a, **kw):
        out = real_write_text(self, content, *a, **kw)
        if self.name == restore.IN_PROGRESS and '"stage": "done"' in content:
            raise OSError(errno.EIO, "close/flush failed after write")
        return out

    def deny_marker(self, *a, **kw):
        if self.name == restore.IN_PROGRESS:
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "write_text", write_then_fail_close)
    monkeypatch.setattr(Path, "unlink", deny_marker)
    with pytest.raises(BackupError, match="أعد تشغيله"):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(Path, "write_text", real_write_text)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert _restart() == "up_to_date"
    _assert_old_state(data)
    assert RestoreEvent.objects.count() == 0  # الحالة قديمة: لا «restored»


@pytest.mark.parametrize(
    "event",
    [
        {"backup_id": "0" * 32, "source_path": "\ud800x", "previous_run_id": "r"},
        {"backup_id": "0" * 32, "detail": "\udcff", "previous_run_id": "r"},
        {"backup_id": "0" * 32, "previous_run_id": "\ud800"},
        {"backup_id": "0" * 32, "safety_copy_path": "/tmp/" + "s" * 300, "previous_run_id": "r"},
    ],
    ids=["source_surrogate", "detail_surrogate", "run_surrogate", "long_safety_path"],
)
def test_malformed_pending_event_does_not_stop_startup(live_store, event):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    aside.mkdir()
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({"aside": aside.name, "stage": "done", "had": [], "event": event}),
        encoding="utf-8",
    )
    assert _restart() == "up_to_date"  # لا انهيار
    assert not (data / restore.IN_PROGRESS).exists()
    assert _rows(data / "store.db") == LIVE_ROWS


def test_stray_connection_that_stays_open_cannot_reset_the_wal(live_store, monkeypatch):
    """(حُوِّل من كشف إلى منع بإذن المالك، DECISIONS ج 2026-11-06.) اتصال دخيل يبقى مفتوحاً على
    قاعدة فارغة في مكان الغائبة: السجل في الجانبي لا يُمس، والقاعدة الفارغة دخيلة تُزال."""
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)
    live = data / "store.db"
    real_rename, real_replace = os.rename, os.replace
    held: list = []

    def stray_holds_after_db_moves(src, dst, *a, **kw):
        out = real_rename(src, dst, *a, **kw)
        if Path(src) == live:
            conn = sqlite3.connect(live)
            conn.execute("PRAGMA user_version")
            held.append(conn)  # يبقى مفتوحاً
        return out

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", stray_holds_after_db_moves)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    try:
        with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
            restore.restore_live(live_store["archive"], live_store["key"])
    finally:
        for conn in held:
            conn.close()
    assert runtime.accepting_writes() and not runtime.switching()
    assert _classify(data, old_rows) == "OLD"


def test_wal_left_in_place_when_its_database_cannot_return_is_parked_beside_it(
    live_store, monkeypatch
):
    """(التهيئة بإذن المالك، DECISIONS ج 2026-11-06.) وضع القاعدة الجديدة يفشل ثم تفشل إعادة
    القديمة: سجلها يبقى معها في الجانبي، فلا يعيد فتح خارجي للمسار الغائب ضبطه، ويعودان معاً في
    التشغيل التالي."""
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)
    live = data / "store.db"
    wal = Path(str(live) + "-wal")
    real_rename, real_replace = os.rename, os.replace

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
    assert (aside / "store.db").exists() and (aside / "store.db-wal").exists()
    assert not wal.exists() and not live.exists()
    _external_open(live)  # أداة خارجية تفتح المسار الغائب
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"


def test_stray_connection_holding_the_real_database_during_the_window_halts_the_rollback(
    live_store, monkeypatch
):
    """اتصال من خيط آخر يفتح القاعدة الحقيقية بين تنحية سجلها وتنحيتها ويبقى مفتوحاً: يمسك فهرس
    سجل جديداً فتخفى الالتزامات الأخيرة على كل اتصال في العملية ولو عادت الملفات كلها سليمة؛ آخر
    تسلسل يكشفه فيتوقف الرجوع، وبعد إعادة التشغيل تعود كاملة."""
    data = live_store["data"]
    live = data / "store.db"
    wal = Path(str(live) + "-wal")
    conn = sqlite3.connect(live, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("INSERT INTO sales_sale VALUES ('d', 7)")
    # التزام في السجل وحده (لم يُنقل إلى القاعدة)
    conn.execute("UPDATE core_sequence SET last = 43 WHERE scope = 'global'")
    pristine = data.parent / "pristine-seq"
    shutil.copytree(data, pristine)
    conn.close()
    _reset(data, pristine)
    old_rows = [("a", 4500), ("b", 1500), ("c", 999), ("d", 7)]
    real_rename, real_replace = os.rename, os.replace
    held: list = []

    def stray_opens_the_real_db_after_its_wal_moves(src, dst, *a, **kw):
        out = real_rename(src, dst, *a, **kw)
        if Path(src) == wal:  # القاعدة ما زالت في مكانها بلا سجلها
            c = sqlite3.connect(live)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("SELECT count(*) FROM sqlite_master").fetchall()
            held.append(c)
        return out

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == data / "settings.json":
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", stray_opens_the_real_db_after_its_wal_moves)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    try:
        with pytest.raises(BackupError, match="آخر التزاماتها"):
            restore.restore_live(live_store["archive"], live_store["key"])
        assert runtime.restart_required() and not runtime.accepting_writes()
    finally:
        for c in held:
            c.close()  # إعادة التشغيل تنهي الاتصال الدخيل
    monkeypatch.setattr(restore.os, "rename", real_rename)
    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    monkeypatch.undo()
    monkeypatch.setenv("RAF_DATA_DIR", str(data))
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"
    assert restore.read_last_sequence(live) == 43
