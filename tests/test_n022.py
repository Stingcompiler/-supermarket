"""N-022 (إعادة المراجعة الخامسة لبوابتَي 3 و5، 2026-11-05). كُتبت لتفشل قبل الإصلاح.

5-U1 فشل ثانٍ أثناء الرجوع، أو ملف دخيل مقفول في مكان القاعدة (Windows)، لا يُعلن «أُعيدت الحالة
السابقة»: العلامة تبقى والنافذة مغلقة والكتابة موقوفة حتى إعادة التشغيل، والتشغيل التالي يعيد
الحالة السابقة كاملة؛
5-U2 القتل بعد مرحلة «تم» لا يُضيع `RestoreEvent`: يُسجَّل في التشغيل التالي من بيانات العلامة؛
3-U2 مرتجع الشراء بالوحدة الأساسية (عبوة واحدة من كرتونة) كما في مرتجع البيع (D-124)؛
3-U3 رد موزون بوحدة شراء معاملها ليس من مضاعفات 1000 على دفعات يستنفد البند بالضبط؛
3-U1 (شق النواة) مفتاح `supplier_payments` في ملخص الإغلاق المحفوظ.
"""

import errno
import os
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import connections

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.cash.models import ShiftClose
from backend.catalog.models import ProductUnit, Unit
from backend.core import runtime, upgrade
from backend.core.money import round_to_pound
from backend.inventory.models import StockBalance
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n023 import _client, _send, _supplier_cash_payment
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import _classify, _prepare
from tests.test_review_n018 import LIVE_ROWS
from tests.test_review_n020 import (
    Kill,
    _assert_new_state,
    _assert_old_state,
    _empty_sqlite,
    _return,
)
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db


def _restart() -> str:
    """التشغيل التالي كما يفعله launcher: عملية جديدة (أعلام مطفأة) ثم الاسترداد ثم الترحيل."""
    runtime.end_switch()
    runtime.resume_writes()
    connections.close_all()
    return upgrade.migrate_with_safety(lambda: None, "9.9.9")["result"]


def _assert_halted(data, aside_has: str):
    """رجوع ناقص: العلامة باقية، النافذة مغلقة، الكتابة موقوفة، وما تعذّرت إعادته في الجانبي."""
    assert (data / restore.IN_PROGRESS).exists()
    assert runtime.switching()
    assert not runtime.accepting_writes()
    asides = list(data.glob(".restore-previous-*"))
    assert len(asides) == 1 and (asides[0] / aside_has).exists(), asides


# ---------- 5-U1: فشل ثانٍ أثناء الرجوع ----------


def test_second_failure_while_putting_settings_back_waits_for_restart_then_recovers(
    live_store, monkeypatch
):
    data = live_store["data"]
    c = _client()  # جلسة قائمة قبل الاستعادة
    settings_path = data / "settings.json"
    real_replace, real_rename = os.replace, os.rename

    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == settings_path:
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    def fail_settings_back(src, dst, *a, **kw):
        if Path(dst) == settings_path:  # الفشل الثاني: أثناء الرجوع نفسه
            raise PermissionError(errno.EACCES, "settings.json still locked")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    monkeypatch.setattr(restore.os, "rename", fail_settings_back)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    # لا «أُعيدت الحالة السابقة» بينما الإعدادات القديمة ما زالت في الجانبي
    _assert_halted(data, "settings.json")
    assert not settings_path.exists()
    r = c.get("/api/status/")  # كل طلب بعدها يقول: أعد التشغيل
    assert r.status_code == 503 and r.json()["error"] == "restart_required", r.content
    assert RestoreEvent.objects.count() == 0
    monkeypatch.setattr(restore.os, "replace", real_replace)
    monkeypatch.setattr(restore.os, "rename", real_rename)
    assert _restart() == "up_to_date"
    _assert_old_state(data)
    assert runtime.accepting_writes() and not runtime.switching()


def test_second_failure_while_putting_the_wal_back_does_not_lose_committed_rows(
    live_store, monkeypatch
):
    data = live_store["data"]
    _, old_rows = _prepare(data, wal=True)  # صف ملتزم في السجل وحده
    live = data / "store.db"
    wal = Path(str(live) + "-wal")
    real_replace, real_rename = os.replace, os.rename

    def fail_placing_db(src, dst, *a, **kw):
        if Path(dst) == live:
            raise PermissionError(errno.EACCES, "store.db locked")
        return real_replace(src, dst, *a, **kw)

    def fail_wal_back(src, dst, *a, **kw):
        if Path(dst) == wal:
            raise PermissionError(errno.EACCES, "store.db-wal locked")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_db)
    monkeypatch.setattr(restore.os, "rename", fail_wal_back)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_halted(data, "store.db-wal")  # القاعدة عادت بلا سجلها الملتزم: لا تُفتح
    monkeypatch.setattr(restore.os, "replace", real_replace)
    monkeypatch.setattr(restore.os, "rename", real_rename)
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"  # الصف الملتزم في السجل عاد مع القاعدة
    assert not (data / restore.IN_PROGRESS).exists()
    assert not list(data.glob(".restore-previous-*"))


def test_locked_foreign_database_under_windows_semantics_waits_for_restart_not_fresh_install(
    live_store, monkeypatch
):
    """Windows: اتصال عرضي أنشأ قاعدة فارغة في مكان الحية وما زال يقفلها؛ إعادة التسمية فوق ملف
    موجود مرفوضة. كان الرجوع يحذف العلامة فيُفتح التطبيق على القاعدة الفارغة كتثبيت جديد."""
    data = live_store["data"]
    live = data / "store.db"
    real_replace, real_rename, real_unlink = os.replace, os.rename, os.unlink
    locked = {"on": True}

    def replace_like_windows(src, dst, *a, **kw):
        if Path(dst) == live:
            _empty_sqlite(live)  # الاتصال العرضي أنشأها لحظة التبديل
            raise PermissionError(errno.EACCES, "The process cannot access the file")
        return real_replace(src, dst, *a, **kw)

    def rename_like_windows(src, dst, *a, **kw):
        if Path(dst).is_file():
            raise FileExistsError(errno.EEXIST, "Cannot create a file when that file exists")
        return real_rename(src, dst, *a, **kw)

    def unlink_locked(path, *a, **kw):
        if Path(path) == live and locked["on"] and Path(path).exists():  # مقفولة ما دامت موجودة
            raise PermissionError(errno.EACCES, "The process cannot access the file")
        return real_unlink(path, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", replace_like_windows)
    monkeypatch.setattr(restore.os, "rename", rename_like_windows)
    monkeypatch.setattr(restore.os, "unlink", unlink_locked)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_halted(data, "store.db")
    # الدخيلة الفارغة ما زالت في مكان القاعدة (بلا جداول)، والنافذة مغلقة دونها؛ القديمة في الجانبي
    assert live.exists() and _rows(next(data.glob(".restore-previous-*")) / "store.db") == LIVE_ROWS
    locked["on"] = False  # إعادة التشغيل تحرر القفل
    monkeypatch.setattr(restore.os, "replace", real_replace)
    assert _restart() == "up_to_date"  # لا fresh_install
    assert _rows(live) == LIVE_ROWS
    _assert_old_state(data)


# ---------- 5-U2: حدث الاستعادة بعد قتل في مرحلة «تم» ----------


def test_kill_after_the_done_stage_still_records_the_restore_event_at_next_start(
    live_store, monkeypatch, base
):
    data, owner = live_store["data"], base["users"]["owner"]
    real_rmtree = shutil.rmtree

    def kill_on_staging_cleanup(path, *a, **kw):
        if Path(path) == data / ".restore-staging":  # أول عملية بعد كتابة «تم»
            raise Kill()
        return real_rmtree(path, *a, **kw)

    monkeypatch.setattr(restore.shutil, "rmtree", kill_on_staging_cleanup)
    with pytest.raises(Kill):
        restore.restore_live(live_store["archive"], live_store["key"], performed_by=owner)
    monkeypatch.setattr(restore.shutil, "rmtree", real_rmtree)
    assert RestoreEvent.objects.count() == 0
    assert _restart() == "up_to_date"
    _assert_new_state(data)
    event = RestoreEvent.objects.get()
    assert str(event.backup_id) == restore.inspect(live_store["archive"]).backup_id
    assert event.performed_by_id == owner.pk
    assert event.result == "restored" and "requires_restart" in event.detail
    assert event.safety_copy_path and Path(event.safety_copy_path).exists()
    assert _restart() == "up_to_date"  # تشغيل آخر لا يكرّره
    assert RestoreEvent.objects.count() == 1


def test_marker_left_after_a_recorded_success_does_not_duplicate_the_event(live_store, monkeypatch):
    data = live_store["data"]
    real_unlink = Path.unlink

    def deny_marker(self, *a, **kw):
        if self.name == restore.IN_PROGRESS:
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", deny_marker)
    restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert (data / restore.IN_PROGRESS).exists()
    assert RestoreEvent.objects.count() == 1
    assert _restart() == "up_to_date"
    _assert_new_state(data)
    assert RestoreEvent.objects.count() == 1


# ---------- 3-U2: مرتجع الشراء بالوحدة الأساسية ----------


def _carton_purchase(base, cost=12_345):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, cost)])
    P.post_purchase(owner, p.id, "pur")
    return p, p.lines.get()


def _return_base(base, pl, base_qty, key):
    ret = PurchaseReturn.objects.create(
        purchase=pl.purchase, reason="تالف", created_by=base["users"]["owner"]
    )
    PurchaseReturnLine.objects.create(
        purchase_return=ret, purchase_line=pl, base_qty_milli=base_qty
    )
    return P.post_purchase_return(base["users"]["owner"], ret.id, key)


def test_purchase_return_of_a_single_pack_from_a_carton_line(base):
    sugar = base["sugar"]
    p, pl = _carton_purchase(base)
    one_pack = round_to_pound(Decimal(12_345) / 12)
    res = _return_base(base, pl, 1_000, "one")  # عبوة واحدة من كرتونة 12
    assert res.result["total"] == one_pack
    assert StockBalance.objects.get(product=sugar).qty_milli == 11_000
    assert outstanding(p.supplier_id) == 12_345 - one_pack
    with pytest.raises(InvalidDocument, match="صحيحة"):
        _return_base(base, pl, 500, "half-pack")  # نصف عبوة لصنف بالقطعة
    with pytest.raises(InvalidDocument, match="تتجاوز"):
        _return_base(base, pl, 12_000, "too-much")
    rest = _return_base(base, pl, 11_000, "rest")
    assert rest.result["total"] == 12_345 - one_pack
    assert StockBalance.objects.get(product=sugar).qty_milli == 0
    assert outstanding(p.supplier_id) == 0
    _ok()


def test_purchase_return_api_accepts_a_base_quantity_and_reports_it(base):
    p, pl = _carton_purchase(base)
    one_pack = round_to_pound(Decimal(12_345) / 12)
    c = _client()
    head = {"purchase_id": str(p.id), "reason": "تالف"}
    line = {"purchase_line_id": str(pl.id)}
    for bad in (
        {**line, "base_qty_milli": 1_000, "qty_milli": 1_000},  # كلتاهما
        {**line},  # لا واحدة
        {**line, "base_qty_milli": 500},  # نصف عبوة
        {**line, "qty_milli": 83},  # 0.083 كرتونة = 0.996 عبوة
        {**line, "base_qty_milli": 13_000},  # فوق المستلم
    ):
        r = _send(c, "post", "/api/purchase-returns/", {**head, "lines": [bad]})
        assert r.status_code == 400, (bad, r.content)
    assert not PurchaseReturn.objects.exists()
    one = {**line, "base_qty_milli": 1_000}
    r = _send(c, "post", "/api/purchase-returns/", {**head, "lines": [one]})
    assert r.status_code == 201, r.content
    assert r.json()["total"] == one_pack
    listed = c.get(f"/api/purchases/{p.id}/returns/").json()
    shown = listed[0]["lines"][0]
    assert shown["base_qty_milli"] == 1_000 and shown["unit_factor_milli"] == 12_000
    posted = _send(c, "post", f"/api/purchase-returns/{r.json()['id']}/post/", {}).json()
    assert posted["result"]["total"] == one_pack
    # بوحدة الشراء ما زال مقبولاً: ربع كرتونة = ثلاث عبوات
    r = _send(c, "post", "/api/purchase-returns/", {**head, "lines": [{**line, "qty_milli": 250}]})
    assert r.status_code == 201, r.content
    assert r.json()["total"] == round_to_pound(Decimal(12_345) * 4 / 12) - one_pack
    detail = c.get(f"/api/purchases/{p.id}/").json()["lines"][0]
    assert detail["returned_base_milli"] == 1_000 and detail["unit_factor_milli"] == 12_000
    _ok()


# ---------- 3-U3: موزون بمعامل ليس من مضاعفات 1000 ----------


def _sack_purchase(base, cost=5_000):
    lentils = base["lentils"]
    sack_unit = Unit.objects.create(code="sack", name_ar="شوال", name_en="sack")
    sack = ProductUnit.objects.create(
        product=lentils, unit=sack_unit, factor_milli=2_500, sale_price=6_000
    )
    p = _purchase(base, [(lentils, sack, 1_000, cost)])  # شوال واحد = 2.5 كجم
    P.post_purchase(base["users"]["owner"], p.id, "pur")
    pl = p.lines.get()
    assert pl.unit_factor_milli == 2_500
    return p, pl


def test_returning_a_sack_in_three_purchase_unit_parts_exhausts_the_line_exactly(base):
    p, pl = _sack_purchase(base)
    amounts = [_return(base, pl, q, f"r{i}").result["total"] for i, q in enumerate([333, 333, 334])]
    assert sum(amounts) == 5_000, amounts
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0  # لا غرام يبقى
    assert outstanding(p.supplier_id) == 0
    _ok()


def test_mixed_base_and_purchase_unit_returns_exhaust_the_line(base):
    p, pl = _sack_purchase(base)
    a = _return_base(base, pl, 832, "kg").result["total"]  # 832 غراماً بالوحدة الأساسية
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 2_500 - 832
    b = _return(base, pl, 668, "rest").result["total"]  # ما بقي بوحدة الشراء (الواجهة تعرض 0.668)
    assert a + b == 5_000
    assert StockBalance.objects.get(product=base["lentils"]).qty_milli == 0
    assert outstanding(p.supplier_id) == 0
    _ok()


# ---------- 3-U1 (النواة): ملخص الإغلاق المحفوظ ----------


def test_close_shift_summary_records_supplier_cash_payments(base):
    shift = _supplier_cash_payment(base, 3_000)  # درج 500 ثم دفعة مورد نقداً 3,000
    res = P.close_shift(base["users"]["owner"], shift.id, 0, "cls", reason="الدرج فارغ")
    assert res.result["supplier_payments"] == -3_000
    assert res.result["expected_cash"] == -2_500
    close = ShiftClose.objects.get(shift=shift)
    assert close.summary["supplier_payments"] == -3_000
    parts = ("opening_cash", "cash_sales", "collections_cash", "refunds", "expenses")
    explained = sum(close.summary[k] for k in parts)
    explained += close.summary["withdrawals"] + close.summary["supplier_payments"]
    assert explained == close.summary["expected_cash"]
