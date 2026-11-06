"""N-033 (إعادة المراجعة العاشرة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-Z1–3-Z4: ترقية حقيقية عبر `migrate` (0004 ثم 0005 ثم الجديد) على قاعدة فيها مرتجعات شراء من
حِقب مختلفة تنتهي برصيد مورد صفر بعد استنفاد البنود: ساعة راجعة، آخر مرتجع قديم ببند واحد،
مرتجعات بين 0004 و0005، وأول مرتجع حديث قُصّ إلى صفر؛
5-Z1 إعادة القاعدة من نسخة الأمان عند البدء بملف مؤقت ثم استبدال ثم فحص سلامة؛
5-Z2 بعد استعادة ناجحة يعرف الخادم أن إعادة التشغيل لنجاح لا لفشل؛
5-Z3 سجل الاستعادة يُكتب قبل حذف العلامة؛
5-Z4 علامة لا تُقرأ: نسختها في المجلد الجانبي تحكي المرحلة، وإلا توقف واضح لا خليط؛
5-Z5 الملفات الموضوعة ومجلد البيانات تُثبَّت على القرص (`fsync`).
"""

import datetime as dt
import os
import shutil
import sqlite3
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.backup.models import RestoreEvent
from backend.catalog.models import ProductUnit, Unit
from backend.core import runtime
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.services import posting as P
from tests.test_backup import _rows, live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart
from tests.test_n023 import _client
from tests.test_n026 import _era_return, _prepare_seq
from tests.test_n028 import _amounts
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import NEW_ROWS, OLD_ROWS, Kill, _classify
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db

T2 = timezone.make_aware(dt.datetime(2026, 11, 2, 0, 0))
T3 = timezone.make_aware(dt.datetime(2026, 11, 3, 0, 0))
LEGACY_AT = timezone.make_aware(dt.datetime(2026, 11, 1, 10, 0))  # قبل 0002: حقبة وحدة الشراء
MID_AT = T2 + dt.timedelta(hours=1)  # بين 0002 و0003: حقبة الأساسية


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


# ---------- أدوات الترقية الحقيقية ----------


def _set_applied(name: str, when):
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE django_migrations SET applied = %s WHERE app = 'purchases' AND name = %s",
            [when, name],
        )


def _migrate(target: str | None = None):
    """كما يفعل التحديث: `migrate` الحقيقي لا دوال الترحيل وحدها (سبب 3-Z1)."""
    args = ["purchases", target] if target else ["purchases"]
    call_command("migrate", *args, verbosity=0)


def _applied_at(name: str):
    with connection.cursor() as cur:
        cur.execute(
            "SELECT applied FROM django_migrations WHERE app = 'purchases' AND name = %s", [name]
        )
        return cur.fetchone()[0]


@pytest.fixture
def upgrade_db():
    """قاعدة ما قبل التحديث: 0002 و0003 مطبّقان بتاريخَيهما، وما بعدهما غير مطبّق؛ وبعد الاختبار
    تعود قاعدة الاختبار إلى آخر ترحيل بتواريخها الأصلية."""
    names = ("0002_purchase_return_base_qty", "0003_purchase_return_line_amount")
    original = {n: _applied_at(n) for n in names}
    _migrate("0003_purchase_return_line_amount")
    _set_applied(names[0], T2)
    _set_applied(names[1], T3)
    yield
    _migrate()
    for n, when in original.items():
        _set_applied(n, when)


def full(pl) -> int:
    return pl.qty_milli * pl.unit_factor_milli // 1000


def returned(pl) -> int:
    from django.db.models import Sum

    return (
        PurchaseReturnLine.objects.filter(
            purchase_line=pl, purchase_return__status="posted"
        ).aggregate(b=Sum("base_qty_milli"))["b"]
        or 0
    )


def credited(pl) -> int:
    from django.db.models import Sum

    return (
        PurchaseReturnLine.objects.filter(
            purchase_line=pl, purchase_return__status="posted"
        ).aggregate(a=Sum("amount"))["a"]
        or 0
    )


def _two_weighed_lines(base, spec, tag):
    """بندا عدس بوحدتَي شراء بمعاملَين؛ `spec` = [(المعامل، الكمية بوحدة الشراء، التكلفة)]."""
    lentils = base["lentils"]
    lines = []
    for i, (factor, qty, cost) in enumerate(spec):
        u = Unit.objects.create(code=f"{tag}{i}", name_ar=f"كيس {factor}", name_en=f"bag{i}")
        pu = ProductUnit.objects.create(product=lentils, unit=u, factor_milli=factor, sale_price=9)
        lines.append((lentils, pu, qty, cost))
    p = _purchase(base, lines)
    P.post_purchase(base["users"]["owner"], p.id, f"pur-{tag}")
    return (p, *p.lines.order_by("line_no"))


def _current(base, p, rows, key):
    """مرتجع بالشيفرة الحالية؛ `rows` = [(بند الشراء، "b" كمية أساسية أو "u" بوحدة الشراء، ق)]."""
    ret = PurchaseReturn.objects.create(
        purchase=p, reason="تالف", created_by=base["users"]["owner"]
    )
    for pl, kind, q in rows:
        field = "base_qty_milli" if kind == "b" else "qty_milli"
        PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, **{field: q})
    res = P.post_purchase_return(base["users"]["owner"], ret.id, key)
    return PurchaseReturn.objects.get(pk=ret.pk), res.result


def _legacy(base, p, entries, total, split, key, at):
    """مرتجع من حقبة قديمة بقيمته المقيَّدة `total` وتوزيع `split` كما تركه 0003 القديم."""
    ret = _era_return(base, p, entries, total, key)
    PurchaseReturn.objects.filter(pk=ret.pk).update(posted_at=at)
    for pl, amount in split.items():
        PurchaseReturnLine.objects.filter(purchase_return=ret, purchase_line=pl).update(
            amount=amount
        )
    return ret


def _exhaust(base, p, pl, key):
    return _current(base, p, [(pl, "b", full(pl) - returned(pl))], key)


def _assert_settled(p, *lines):
    """بعد استنفاد كل البنود: المورد لا يدين ولا يُدان، وكل بند قُيِّد له إجماليه بالضبط."""
    assert outstanding(p.supplier_id) == 0
    for pl in lines:
        assert credited(pl) == pl.total, (pl.line_no, credited(pl), pl.total)
    _ok()


# ---------- 3-Z1: ساعة راجعة في سلسلة الترحيل الحقيقية ----------


@pytest.mark.django_db(transaction=True)
def test_a_clock_back_return_survives_the_real_upgrade_chain(base, upgrade_db):
    """R2 اعتُمد بالشيفرة الحالية وساعة الجهاز راجعة إلى ما قبل 0002؛ 0004 كان يعيد توزيعه بصيغة
    وحدة الشراء قبل أن يراه 0005 فيحسبه «حالياً» ويتخطاه (3-Z1)."""
    p, a, b = _two_weighed_lines(base, [(777, 2_000, 12_000), (777, 3_000, 8_000)], "z1")
    _current(base, p, [(b, "b", 100)], "r1")
    r2, _ = _current(base, p, [(a, "u", a.qty_milli), (b, "b", 350)], "r2")
    assert _amounts(r2) == {a.id: 24_000, b.id: 3_603}  # 0004 كان يجعلها [24,003، 3,600]
    PurchaseReturn.objects.filter(pk=r2.pk).update(posted_at=LEGACY_AT)  # الساعة رجعت
    before = _amounts(r2)
    _migrate()  # 0004 ثم 0005 ثم 0006 كما في التحديث
    assert _amounts(r2) == before  # ما كتبه الاعتماد لا يُمس
    _exhaust(base, p, b, "r3")
    _assert_settled(p, a, b)


# ---------- 3-Z2: آخر مرتجع قديم للبند ببند واحد ----------


@pytest.mark.django_db(transaction=True)
def test_a_wrong_split_followed_by_a_single_line_legacy_return_is_settled(base, upgrade_db):
    """مرتجع الأساسية ذو بندين وُزِّع قديماً خطأً (12 جنيهاً من ب إلى أ)، ثم مرتجع ببند واحد على أ
    من الحقبة نفسها، ثم استُنفد أ بالشيفرة الحالية من التوزيع الخاطئ. 0005 كان يتخطاه: لا بند
    آخر في آخر مرتجع قديم لأ يحمل الفرق (3-Z2)."""
    p, a, b = _two_weighed_lines(base, [(777, 1_000, 8_858), (333, 3_000, 25_435)], "z2")
    assert (a.total, b.total) == (8_858, 76_305)
    _legacy(base, p, [(a, 461), (b, 484)], 42_225, {a: 5_268, b: 36_957}, "m1", MID_AT)
    _legacy(base, p, [(a, 100)], 1_140, {a: 1_140}, "m2", MID_AT + dt.timedelta(minutes=5))
    _exhaust(base, p, a, "xa")  # من التوزيع الخاطئ
    _migrate()
    _exhaust(base, p, b, "xb")
    _assert_settled(p, a, b)


# ---------- 3-Z3: مرتجعات بين 0004 و0005 ----------


@pytest.mark.django_db(transaction=True)
def test_returns_posted_between_0004_and_0005_are_settled(base, upgrade_db):
    """قاعدة شغّلت إصدار 0004 بلا 0005 واعتمدت فيه مرتجعاً: 0005 كان يُرجع حصة البند إلى ما قبل
    0004 من أول مرتجع حديث فيفسد ما حُسب بعده (3-Z3)."""
    p, a, b = _two_weighed_lines(base, [(777, 1_000, 8_858), (333, 3_000, 25_435)], "z3")
    _legacy(base, p, [(a, 461), (b, 484)], 42_225, {a: 5_268, b: 36_957}, "m1", MID_AT)
    _current(base, p, [(a, "b", 100)], "c1")  # من التوزيع الخاطئ
    _migrate("0004_purchase_return_line_amount_by_era")  # إصدار cb46db2
    _exhaust(base, p, a, "c2")  # من توزيع 0004
    _migrate()  # إصدار اليوم
    _exhaust(base, p, b, "c3")
    _assert_settled(p, a, b)


# ---------- 3-Z4: أول مرتجع حديث قُصّ إلى صفر ----------


@pytest.mark.django_db(transaction=True)
def test_a_first_current_return_clipped_to_zero_does_not_break_the_upgrade(base, upgrade_db):
    p, a, b = _two_weighed_lines(base, [(777, 1_000, 8_858), (333, 3_000, 25_435)], "z4")
    # أ قُيِّد له قديماً أكثر من قيمة ما رُدّ منه: أول مرتجع حديث صغير عليه يُقصّ إلى صفر
    _legacy(base, p, [(a, 461), (b, 484)], 42_225, {a: 5_400, b: 36_825}, "m1", MID_AT)
    _, tiny = _current(base, p, [(a, "b", 1)], "t")
    assert tiny["total"] == 0
    _exhaust(base, p, a, "xa")
    _migrate()
    _exhaust(base, p, b, "xb")
    _assert_settled(p, a, b)


# ---------- خصائص الترحيل الجديد ----------


@pytest.mark.django_db(transaction=True)
def test_the_rebalance_is_idempotent_and_never_changes_what_was_credited(base, upgrade_db):
    p, a, b = _two_weighed_lines(base, [(777, 1_000, 8_858), (333, 3_000, 25_435)], "z5")
    _legacy(base, p, [(a, 461), (b, 484)], 42_225, {a: 5_268, b: 36_957}, "m1", MID_AT)
    _legacy(base, p, [(a, 100)], 1_140, {a: 1_140}, "m2", MID_AT + dt.timedelta(minutes=5))
    _exhaust(base, p, a, "xa")
    totals_before = dict(PurchaseReturn.objects.values_list("number", "total"))
    payable_before = outstanding(p.supplier_id)
    _migrate()
    first = {rl.id: rl.amount for rl in PurchaseReturnLine.objects.all()}
    assert dict(PurchaseReturn.objects.values_list("number", "total")) == totals_before
    assert outstanding(p.supplier_id) == payable_before  # التوزيع وحده يتغيّر
    import importlib

    m6 = importlib.import_module(
        "backend.purchases.migrations.0006_purchase_return_line_amount_rebalance"
    )
    from django.apps import apps

    assert m6.rebalance(apps) == 0  # لا شيء يتغيّر في التطبيق الثاني
    assert {rl.id: rl.amount for rl in PurchaseReturnLine.objects.all()} == first


@pytest.mark.django_db(transaction=True)
def test_consistent_returns_keep_their_amounts_and_their_line_sums(base, upgrade_db):
    """مرتجعات اعتُمدت كلها بالشيفرة الحالية: الترحيل لا يغيّر حرفاً، ومجموع بنود كل مرتجع قيمته."""
    p, a, b = _two_weighed_lines(base, [(777, 1_000, 8_858), (333, 3_000, 25_435)], "z6")
    r1, _ = _current(base, p, [(a, "b", 300), (b, "b", 400)], "r1")
    r2, _ = _current(base, p, [(a, "b", 200)], "r2")
    before = {r1.pk: _amounts(r1), r2.pk: _amounts(r2)}
    _migrate()
    assert {r1.pk: _amounts(r1), r2.pk: _amounts(r2)} == before
    for r in (r1, r2):
        r.refresh_from_db()
        assert sum(rl.amount for rl in r.lines.all()) == r.total


@pytest.mark.django_db(transaction=True)
def test_money_credited_beyond_a_returned_value_is_absorbed_by_an_open_line(base, upgrade_db):
    """قُيِّد للمورد قديماً أكثر من قيمة ما رُدّ (حقبة سعّرت كل سطر وحده) وبند أ استُنفد: الفائض
    يُحمل على البند المفتوح فيُقصّ من مرتجعه التالي، ولا يصير المورد مديناً عند استنفاده."""
    p, a, b = _two_weighed_lines(base, [(777, 3_000, 25_435), (333, 1_000, 8_858)], "z7")
    assert (a.total, b.total) == (76_305, 8_858)
    # الحقيقة بالصيغة الحالية لـ(كل أ، 100 من ب) = 76,305 + 2,660 = 78,965؛ قُيِّد 78,980
    _legacy(base, p, [(a, 2_331), (b, 100)], 78_980, {a: 76_305, b: 2_675}, "m1", LEGACY_AT)
    _migrate()  # 0004 كان يضع الفرق على أكبر بند وهو المستنفد: أ 76,323
    assert credited(a) == a.total
    assert credited(b) == 2_660 + 15  # الفائض على البند المفتوح لا على المستنفد
    _exhaust(base, p, b, "xb")
    _assert_settled(p, a, b)


# ---------- 5-Z1: إعادة القاعدة من نسخة الأمان بملف مؤقت ----------


def _halt_with_lost_wal(live_store):
    """استعادة فاشلة توقفت وقاعدتها في الجانبي، ثم ضاع سجل WAL (حالة 5-X1): التشغيل التالي يعيد
    القاعدة من نسخة الأمان."""
    import errno

    data = live_store["data"]
    live = data / "store.db"
    _prepare_seq(data)
    with pytest.MonkeyPatch.context() as mp:
        real_replace, real_rename = os.replace, os.rename

        def fail_placing_db(src, dst, *a, **kw):
            if Path(dst) == live:
                raise PermissionError(errno.EACCES, "store.db locked")
            return real_replace(src, dst, *a, **kw)

        def fail_db_back(src, dst, *a, **kw):
            if Path(dst) == live:
                raise PermissionError(errno.EACCES, "store.db still locked")
            return real_rename(src, dst, *a, **kw)

        mp.setattr(restore.os, "replace", fail_placing_db)
        mp.setattr(restore.os, "rename", fail_db_back)
        with pytest.raises(BackupError):
            restore.restore_live(live_store["archive"], live_store["key"])
    aside = next(data.glob(".restore-previous-*"))
    (aside / "store.db-wal").unlink()
    (aside / "store.db-shm").unlink(missing_ok=True)
    safety = next((data / "backups").glob("safety-before-restore-*.db"))
    return live, safety


def test_a_power_cut_while_copying_the_safety_copy_never_leaves_a_damaged_database(live_store):
    data = live_store["data"]
    live, safety = _halt_with_lost_wal(live_store)
    real_copy = shutil.copyfile

    def torn_copy(src, dst, *a, **kw):
        if Path(src) == safety:
            blob = Path(src).read_bytes()
            with open(dst, "wb") as fh:
                fh.write(blob[: len(blob) // 2])
                fh.write(b"\0" * (len(blob) - len(blob) // 2))  # الحجم ثبت والبيانات لم تُكتب
            raise Kill("power cut during copy")
        return real_copy(src, dst, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(shutil, "copyfile", torn_copy)
        with pytest.raises(Kill):
            _restart()
    assert (data / restore.IN_PROGRESS).exists()  # لم يُقبل شيء بعد
    assert _restart() == "up_to_date"
    c = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"  # كانت «malformed»
    c.close()
    assert _rows(live) == OLD_ROWS + [("d", 7)]
    assert restore._last_sequence(live) == 43


def test_recovery_from_the_safety_copy_checks_integrity_before_accepting(live_store):
    live, safety = _halt_with_lost_wal(live_store)
    real_copy = shutil.copyfile

    def corrupting_copy(src, dst, *a, **kw):
        real_copy(src, dst, *a, **kw)
        if Path(src) == safety:
            with open(dst, "r+b") as fh:  # البايتات وصلت تالفة
                fh.seek(4096 * 2)
                fh.write(b"\xff" * 2048)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(shutil, "copyfile", corrupting_copy)
        from backend.core import upgrade

        with pytest.raises(upgrade.UpgradeError):
            _restart()
    assert _rows(live) == OLD_ROWS  # القاعدة التي كانت لم تُستبدل بتالفة


# ---------- 5-Z2: إعادة التشغيل بعد نجاح لا تُسمّى فشلاً ----------


def test_after_a_successful_restore_the_api_says_restart_for_success_not_failure(live_store, base):
    c = _client()
    restore.restore_live(live_store["archive"], live_store["key"])
    assert runtime.restart_required() and runtime.restart_reason() == "restored"
    r = c.get("/api/status/")
    assert r.status_code == 503 and r.json()["error"] == "restart_required"
    assert r.json()["reason"] == "restored"
    assert "فاشلة" not in r.json()["detail"] and "فشل" not in r.json()["detail"]
    assert "اكتملت" in r.json()["detail"]


def test_after_a_halted_rollback_the_api_still_says_the_restore_failed(base):
    c = _client()
    runtime.begin_switch()
    runtime.require_restart()  # الرجوع الناقص كما كان
    r = c.get("/api/status/")
    assert r.status_code == 503 and r.json()["reason"] == "recovery"
    assert "فاشلة" in r.json()["detail"]
    runtime.resume_writes()
    assert runtime.restart_reason() is None


# ---------- 5-Z3: السجل قبل حذف العلامة ----------


def test_a_power_cut_before_the_restore_event_is_written_does_not_lose_it(live_store):
    data = live_store["data"]

    def cut(**kw):
        assert (data / restore.IN_PROGRESS).exists()  # العلامة ما زالت تحكي
        raise Kill("power cut before RestoreEvent insert")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RestoreEvent.objects, "create", cut)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])
    assert _restart() == "up_to_date"
    assert _classify(data, OLD_ROWS) == "NEW"
    assert RestoreEvent.objects.count() == 1  # كان 0
    assert not (data / restore.IN_PROGRESS).exists()


# ---------- 5-Z4: علامة لا تُقرأ ----------


def _restore_killed_during_cleanup(live_store, keep_copy: bool):
    """استعادة اكتملت (مرحلة «تم») وقُتلت أثناء حذف الجانبي بعد حذف الإعدادات والوسائط منه."""
    data = live_store["data"]
    real_rmtree = shutil.rmtree

    def partial_rmtree(path, *a, **kw):
        path = Path(path)
        if restore.ASIDE_NAME.match(path.name):
            (path / "settings.json").unlink(missing_ok=True)
            real_rmtree(path / "media", ignore_errors=True)
            if not keep_copy:
                for p in path.iterdir():
                    if p.suffix == ".json":
                        p.unlink()
            raise Kill("power cut while deleting the side folder")
        return real_rmtree(path, *a, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore.shutil, "rmtree", partial_rmtree)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])
    (data / restore.IN_PROGRESS).write_bytes(b'{"aside": ".restore-prev')  # معطوبة
    return data


def test_an_unreadable_marker_is_read_from_its_copy_in_the_side_folder(live_store):
    data = _restore_killed_during_cleanup(live_store, keep_copy=True)
    assert _restart() == "up_to_date"
    assert _classify(data, OLD_ROWS) == "NEW"  # كان خليطاً: قاعدة قديمة وإعدادات جديدة
    assert RestoreEvent.objects.count() == 1
    assert not list(data.glob(".restore-previous-*"))


def test_an_unreadable_marker_without_its_copy_stops_instead_of_guessing(live_store):
    data = _restore_killed_during_cleanup(live_store, keep_copy=False)
    from backend.core import upgrade

    with pytest.raises(upgrade.UpgradeError, match="علامة الاستعادة"):
        _restart()
    aside = next(data.glob(".restore-previous-*"))
    assert (aside / "store.db").exists()  # لا شيء حُذف ولا شيء خُلط
    assert _rows(data / "store.db") == NEW_ROWS
    assert (data / restore.IN_PROGRESS).exists()


def test_an_unreadable_marker_with_an_older_side_folder_still_rolls_back_from_the_copy(
    live_store,
):
    """جانبي قديم من رجوع ناقص سابق + علامة معطوبة بعد تنحية السجل وقبل القاعدة: كان يُترك السجل في
    الجانبي ويعمل التطبيق بلا آخر بيع (OLD_LOST)."""
    data = live_store["data"]
    _, old_rows = _prepare_seq(data)
    leftover = data / ".restore-previous-20250101-000000"
    leftover.mkdir()
    (leftover / "settings.json").write_text('{"old": "leftover"}', encoding="utf-8")
    real_move = restore._move_aside

    def kill_before_db(src, aside_dir, name):
        if name == "store.db":
            raise Kill("power cut before moving the database aside")
        return real_move(src, aside_dir, name)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(restore, "_move_aside", kill_before_db)
        with pytest.raises(Kill):
            restore.restore_live(live_store["archive"], live_store["key"])
    (data / restore.IN_PROGRESS).write_bytes(b"")
    assert _restart() == "up_to_date"
    assert _rows(data / "store.db") == old_rows  # السجل عاد مع قاعدته
    assert restore._last_sequence(data / "store.db") == 43
    assert (leftover / "settings.json").exists()  # الجانبي القديم لا يُمس


# ---------- 5-Z5: التثبيت على القرص ----------


def test_placed_files_and_the_data_dir_are_fsynced(live_store, monkeypatch):
    data = live_store["data"]
    synced = []
    real = restore._fsync_path

    def spy(path):
        synced.append(Path(path))
        return real(path)

    monkeypatch.setattr(restore, "_fsync_path", spy)
    restore.restore_live(live_store["archive"], live_store["key"])
    names = {p.name for p in synced}
    assert "store.db" in names  # القاعدة الموضوعة
    assert data in synced  # المجلد بعد استبدال العلامة ووضع الملفات
