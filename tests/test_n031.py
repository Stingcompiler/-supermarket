"""N-031 (إعادة المراجعة التاسعة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-Y1 ترحيل `0005` يطابق حصص ما قبل 0003 مع ما حُسب بعده من التوزيع القديم، فلا يختلف المستحق بعد
الاستنفاد؛ 3-Y3 الحقبة بالتسلسل أيضاً لا بالساعة وحدها، ويسجَّل تسلسل التطبيق؛
5-Y1 علامة الاستعادة تُكتب ذرّياً، وعلامة لا تُقرأ لا توقف التشغيل إن لم يكن ما يُستعاد؛
5-Y3 خطأ ملف بين إغلاق النافذة وبدء التبديل يعود خطأ استعادة واضحاً لا 500؛
5-Y4 الاسترداد لا يستبدل قاعدة أحدث من العلامة؛ الرسائل: المهلة تذكر القراءة، وبعد النجاح «أعد
التشغيل».
"""

import datetime as dt
import errno
import importlib
import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest
from django.apps import apps
from django.utils import timezone

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.core import runtime
from backend.core.models import Sequence
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart, _return_base
from tests.test_n023 import _client
from tests.test_n026 import _era_return, _prepare_seq
from tests.test_n028 import LEGACY_AT, T2, _amounts
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_review_n018 import LIVE_ROWS
from tests.test_review_n020 import Kill, _assert_old_state
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db

MIG_0004 = "backend.purchases.migrations.0004_purchase_return_line_amount_by_era"
MIG_0005 = "backend.purchases.migrations.0005_purchase_return_line_amount_reconcile"
T3 = T2 + dt.timedelta(days=1)


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


def _m4():
    return importlib.import_module(MIG_0004)


def _m5():
    return importlib.import_module(MIG_0005)


def _apply_0005(t2=T2, t3=T3):
    m5 = _m5()
    current = m5.current_return_ids(apps, t3)
    m5.recompute_amounts(apps, t2, current)
    return m5.reconcile_post_t3(apps, current)


# ---------- 3-Y1 ----------


def _two_weighed_lines(base):
    from backend.catalog.models import ProductUnit, Unit

    lentils = base["lentils"]
    ua = Unit.objects.create(code="b777", name_ar="كيس 777", name_en="bag")
    ub = Unit.objects.create(code="b333", name_ar="كيس 333", name_en="bag")
    a_unit = ProductUnit.objects.create(product=lentils, unit=ua, factor_milli=777, sale_price=9)
    b_unit = ProductUnit.objects.create(product=lentils, unit=ub, factor_milli=333, sale_price=9)
    p = _purchase(base, [(lentils, a_unit, 1_000, 8_858), (lentils, b_unit, 3_000, 25_435)])
    P.post_purchase(base["users"]["owner"], p.id, "pur")
    a, b = list(p.lines.order_by("line_no"))
    assert (a.total, b.total) == (8_858, 76_305)
    return p, a, b


def test_0005_reconciles_pre_0003_shares_with_returns_computed_after_0003(base):
    """قاعدة عملت بـ0003 الأول: مرتجع حقبة الأساسية ذو بندين وُزِّع قديماً [5,268، 36,957]
    (الحقيقة [5,256، 36,969])، ثم استُنفد البند الأول بالشيفرة الحالية من ذاك التوزيع، ثم طُبِّق
    0004 ثم 0005."""
    p, a, b = _two_weighed_lines(base)
    pre = _era_return(base, p, [(a, 461), (b, 484)], 42_225, "pre")
    PurchaseReturn.objects.filter(pk=pre.pk).update(posted_at=T2 + dt.timedelta(hours=1))
    PurchaseReturnLine.objects.filter(purchase_return=pre, purchase_line=a).update(amount=5_268)
    PurchaseReturnLine.objects.filter(purchase_return=pre, purchase_line=b).update(amount=36_957)
    exhaust_a = _return_base(base, a, 777 - 461, "xa")  # بعد 0003: من التوزيع القديم
    assert exhaust_a.result["total"] == 8_858 - 5_268
    _m4().recompute_amounts(apps, T2, T3)  # الترحيل 0004 كما جرى: يعيد التوزيع
    assert _amounts(pre) == {a.id: 5_256, b.id: 36_969}
    assert _apply_0005() == 1
    assert _amounts(pre) == {a.id: 5_268, b.id: 36_957}  # حصة البند المستنفد كما قُيِّد له فعلاً
    rest_b = _return_base(base, b, 999 - 484, "xb")
    assert rest_b.result["total"] == 76_305 - 36_957
    assert outstanding(p.supplier_id) == 0  # كان 12
    _ok()


def test_0005_is_idempotent_and_leaves_consistent_data_alone(base):
    p, a, b = _two_weighed_lines(base)
    pre = _era_return(base, p, [(a, 461), (b, 484)], 42_225, "pre")
    PurchaseReturn.objects.filter(pk=pre.pk).update(posted_at=T2 + dt.timedelta(hours=1))
    _m4().recompute_amounts(apps, T2, T3)
    _return_base(base, a, 777 - 461, "xa")  # بعد 0004: من التوزيع الصحيح
    assert _apply_0005() == 0 and _apply_0005() == 0
    assert _amounts(pre) == {a.id: 5_256, b.id: 36_969}
    _return_base(base, b, 999 - 484, "xb")
    assert outstanding(p.supplier_id) == 0


# ---------- 3-Y3 ----------


def test_a_current_return_whose_clock_went_back_is_not_recomputed(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 120_000), (sugar, carton, 1_000, 120_000)])
    P.post_purchase(owner, p.id, "pur")
    l1, l2 = list(p.lines.order_by("line_no"))
    first = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=owner)
    PurchaseReturnLine.objects.create(purchase_return=first, purchase_line=l1, base_qty_milli=1_000)
    P.post_purchase_return(owner, first.id, "r1")  # بعد 0003 بالساعة والتسلسل
    second = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=owner)
    PurchaseReturnLine.objects.create(
        purchase_return=second, purchase_line=l1, base_qty_milli=2_000
    )
    PurchaseReturnLine.objects.create(purchase_return=second, purchase_line=l2, qty_milli=250)
    P.post_purchase_return(owner, second.id, "r2")
    PurchaseReturn.objects.filter(pk=second.pk).update(posted_at=LEGACY_AT)  # الساعة رجعت
    before = _amounts(second)
    t3 = timezone.now() - dt.timedelta(minutes=1)
    assert second.pk in _m5().current_return_ids(apps, t3)  # تسلسله أكبر من أول مرتجع بعد 0003
    _m5().recompute_amounts(apps, T2, _m5().current_return_ids(apps, t3))
    assert _amounts(second) == before  # لم يُمس؛ 0004 كان يعيد توزيعه بصيغة قديمة


def test_0005_records_the_sequence_at_apply_time():
    from backend.services._tx import next_sequence

    last = next_sequence()
    _m5().record_apply_sequence(apps)
    assert Sequence.objects.get(scope="purchases.0005").last == last


# ---------- 5-Y1: علامة ذرّية ----------


def test_a_torn_marker_write_keeps_the_previous_marker_and_the_next_start_rolls_back(
    live_store, monkeypatch
):
    data = live_store["data"]
    real_write_text = Path.write_text

    def torn(self, content, *a, **kw):
        if restore.IN_PROGRESS in self.name and '"stage": "placing"' in content:
            real_write_text(self, content[: len(content) // 2], *a, **kw)  # انقطاع التيار
            raise Kill()
        return real_write_text(self, content, *a, **kw)

    monkeypatch.setattr(Path, "write_text", torn)
    with pytest.raises(Kill):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(Path, "write_text", real_write_text)
    marker = json.loads((data / restore.IN_PROGRESS).read_text(encoding="utf-8"))
    assert marker["stage"] == "aside"  # العلامة السابقة سليمة؛ الممزق هو الملف المؤقت وحده
    assert _restart() == "up_to_date"  # كان: «قاعدة البيانات غائبة» وتوقف دائم
    _assert_old_state(data)
    assert not (data / restore.TMP_DIR).exists()  # البقية المؤقتة أُزيلت عند التشغيل


def test_an_unreadable_marker_with_nothing_to_recover_does_not_stop_startup(live_store):
    data = live_store["data"]
    (data / restore.IN_PROGRESS).write_bytes(b'{"aside": ".restore-previous-2026')  # ممزقة
    (data / ".restore-previous-20260101-000000").mkdir()  # جانبي فارغ
    assert _restart() == "up_to_date"
    assert not (data / restore.IN_PROGRESS).exists()
    assert not list(data.glob(".restore-previous-*"))
    assert _rows(data / "store.db") == LIVE_ROWS


# ---------- 5-Y3 ----------


def test_a_file_vanishing_between_closing_the_window_and_the_switch_is_a_backup_error(
    live_store, monkeypatch
):
    data = live_store["data"]
    _prepare_seq(data)
    wal = data / "store.db-wal"
    real_stat, hits = Path.stat, {"n": 0}

    def flaky_stat(self, *a, **kw):
        if self == wal and runtime.switching():
            hits["n"] += 1
            if hits["n"] == 3:  # `exists()` ثم `is_file()` مرّا، واختفى الملف قبل `stat()` للبصمة
                raise FileNotFoundError(errno.ENOENT, "gone", str(self))
        return real_stat(self, *a, **kw)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    with pytest.raises(BackupError):
        restore.restore_live(live_store["archive"], live_store["key"])
    assert not runtime.switching() and runtime.accepting_writes()
    assert not (data / ".restore-staging").exists()
    assert _rows(data / "store.db") == LIVE_ROWS + [("d", 7)]


# ---------- 5-Y4 ----------


def test_recovery_keeps_a_database_newer_than_the_marker(live_store):
    data = live_store["data"]
    live = data / "store.db"
    _prepare_seq(data)  # التسلسل 43

    def set_seq(path, value):
        c = sqlite3.connect(path, isolation_level=None)
        c.execute("UPDATE core_sequence SET last = ? WHERE scope = 'global'", (value,))
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()

    safety = data / "backups" / "safety-before-restore-20260101-000000.db"
    safety.parent.mkdir(exist_ok=True)
    shutil.copyfile(live, safety)
    set_seq(live, 44)  # القاعدة أحدث من العلامة: التزام بعد قراءة التسلسل
    aside = data / ".restore-previous-20260101-000000"
    aside.mkdir()
    (data / restore.IN_PROGRESS).write_text(
        json.dumps(
            {
                "aside": aside.name,
                "stage": "placing",
                "had": ["store.db"],
                "seq": 43,
                "safety": str(safety),
            }
        ),
        encoding="utf-8",
    )
    assert _restart() == "up_to_date"
    assert restore._last_sequence(live) == 44  # لم تُستبدل بنسخة أقدم
    assert not (data / restore.IN_PROGRESS).exists()


# ---------- الرسائل ----------


def test_timeout_message_mentions_reads_and_success_asks_for_a_restart(
    live_store, monkeypatch, base
):
    monkeypatch.setattr(restore, "INFLIGHT_WAIT_S", 0.2)
    release = threading.Event()

    def old_read():
        runtime.begin_read()
        try:
            release.wait(5)
        finally:
            runtime.end_read()

    t = threading.Thread(target=old_read)
    t.start()
    try:
        with pytest.raises(BackupError, match="قراءة"):
            restore.restore_live(live_store["archive"], live_store["key"])
    finally:
        release.set()
        t.join()
    c = _client()
    restore.restore_live(live_store["archive"], live_store["key"])
    assert runtime.restart_required()  # بعد النجاح: «أعد التشغيل» لا «قيد الإغلاق»
    r = c.get("/api/status/")
    assert r.status_code == 503 and r.json()["error"] == "restart_required"
