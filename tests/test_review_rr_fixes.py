"""إصلاحات إعادة مراجعة البوابتين 3 و5 (N-013، N-014). كُتبت لتفشل قبل الإصلاح (خطة المراجعة 6).

3-N2 بند مكرر في مرتجع واحد يتجاوز المتبقي؛ 3-N3 قيمة المرتجعات المتتالية تراكمية فتستنفد البند
بالضبط؛ 3-N1 ترتيب عكس التسعير بالتسلسل لا بساعة الجهاز؛ 3-N6 لا عكس كامل لفاتورة عليها مرتجع.
5-N1 رجوع الاستعادة لا يحذف WAL قاعدة لم تتحرك ويستأنف الكتابة؛ 5-N2 manifest بأنواع خاطئة يُرفض
بوضوح؛ علامة استيراد بلا معرّف تُتجاهل؛ فحص سلامة النسخة يشمل manifest؛ احتفاظ بعشرين نسخة.
"""

import datetime as dt
import errno
import json
import shutil
import sqlite3
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest
from django.utils import timezone

from backend.backup import reader, restore, retention
from backend.backup.errors import BackupError, CorruptArchiveError
from backend.backup.models import BackupArtifact
from backend.catalog import reprice
from backend.core import runtime
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory.models import StockBalance
from backend.ledger.payables import outstanding
from backend.purchases.models import PurchaseReturn, PurchaseReturnLine
from backend.sales.models import Sale, SalesReturn
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument
from tests.test_backup import PHRASE, _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import _backdate, live_store  # noqa: F401 (fixture)
from tests.test_review_gate3_fixes import NOW, _purchase, _shift

pytestmark = pytest.mark.django_db


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _carton_sale(base, payments=None, extra_lines=()):
    """شراء كرتونتين (24 عبوة بتكلفة 1,000) ثم بيع كرتونة بـ17,000 نقداً (وبنود إضافية إن طُلبت)."""
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    P.post_purchase(owner, _purchase(base, [(sugar, carton, 2_000, 12_000)]).id, "pur")
    shift = _shift(base)
    lines = [P.LineInput(product_id=str(sugar.id), qty_milli=1_000, product_unit_id=str(carton.id))]
    lines += list(extra_lines)
    total = 17_000 + sum(ln.qty_milli * base["lentils"].sale_price // 1000 for ln in extra_lines)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=lines,
            payments=payments or [P.PaymentInput(method="cash", amount=total)],
        ),
        "sale",
        now=NOW,
    )
    return Sale.objects.get(pk=sale.document_id), shift


def _ret(base, sale, shift, key, lines, cash):
    return P.post_sales_return(
        base["users"]["owner"],
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=lines,
            reason="مرتجع",
            cash_refund=cash,
            shift_id=str(shift.id),
        ),
        key,
        now=NOW,
    )


# ---------- 3-N2: بند مكرر في مرتجع واحد ----------


def test_sales_return_aggregates_duplicate_lines_before_checking_remaining(base):
    sale, shift = _carton_sale(base)
    line = sale.lines.get()
    dup = [P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=1_000)] * 2
    with pytest.raises(InvalidDocument, match="القابلة للرد"):
        _ret(base, sale, shift, "dup", dup, 34_000)
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 12_000
    assert not SalesReturn.objects.exists()
    # بندان ضمن المتبقي يُجمعان: عبوتان من 12 = 2,833 تراكمياً (1,417 + 1,416)
    two = [P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=1_000)] * 2
    res = _ret(base, sale, shift, "two", two, 2_833)
    assert res.result["total"] == 2_833
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 14_000
    _ok()


def test_purchase_return_aggregates_duplicate_lines_before_checking_remaining(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 2_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    ret = PurchaseReturn.objects.create(purchase=p, reason="تالف", created_by=owner)
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=2_000)
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=2_000)
    with pytest.raises(InvalidDocument, match="المتبقي"):
        P.post_purchase_return(owner, ret.id, "pret")
    assert StockBalance.objects.get(product=sugar).qty_milli == 24_000
    assert outstanding(p.supplier_id) == 24_000
    _ok()


# ---------- 3-N3: المرتجعات المتتالية تستنفد البند بالضبط ----------


def _cumulative(total: int, k: int, n: int) -> int:
    return int((Decimal(total) * k / n).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def test_pack_by_pack_returns_sum_exactly_to_the_line_total(base):
    sale, shift = _carton_sale(base)
    line = sale.lines.get()
    refunded = 0
    for k in range(1, 13):
        expected = _cumulative(17_000, k, 12) - refunded  # 1,417 / 1,416 / 1,417 …
        res = _ret(
            base,
            sale,
            shift,
            f"pack-{k}",
            [P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=1_000)],
            expected,
        )
        assert res.result["total"] == expected
        refunded += expected
    assert refunded == 17_000
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 24_000
    with pytest.raises(InvalidDocument, match="القابلة للرد"):
        _ret(
            base,
            sale,
            shift,
            "pack-13",
            [P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=1_000)],
            1_417,
        )
    _ok()


def test_returns_never_exceed_line_total_with_two_lines(base):
    lentils = base["lentils"]
    P.post_opening_stock(base["users"]["owner"], lentils.id, 10_000, 2_000_000, "op-l")
    sale, shift = _carton_sale(
        base, extra_lines=[P.LineInput(product_id=str(lentils.id), qty_milli=10_000)]
    )  # 17,000 + 24,000 = 41,000 نقداً
    carton_line = sale.lines.get(product=base["sugar"])
    lentil_line = sale.lines.get(product=lentils)
    refunded = 0
    for k in range(1, 13):
        amount = _cumulative(17_000, k, 12) - refunded
        _ret(
            base,
            sale,
            shift,
            f"c-{k}",
            [P.ReturnLineInput(sale_line_id=str(carton_line.id), base_qty_milli=1_000)],
            amount,
        )
        refunded += amount
    assert refunded == 17_000  # لا 17,004
    # العدس كاملاً بعد ذلك: 24,000 كلها قابلة للرد
    res = _ret(
        base,
        sale,
        shift,
        "lentils",
        [P.ReturnLineInput(sale_line_id=str(lentil_line.id), qty_milli=10_000)],
        24_000,
    )
    assert res.result["total"] == 24_000
    _ok()


def test_weighed_line_returned_in_steps_ends_exactly(base):
    owner, lentils = base["users"]["owner"], base["lentils"]
    P.post_opening_stock(owner, lentils.id, 10_000, 2_000_000, "op")
    shift = _shift(base)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(lentils.id), qty_milli=2_800, unit_price=2_400)],
            payments=[P.PaymentInput(method="cash", amount=6_720)],
        ),
        "w",
        now=NOW,
    )
    sale = Sale.objects.get(pk=sale.document_id)
    line = sale.lines.get()
    refunded = 0
    for k, step in enumerate((933, 933, 934), 1):
        done = 933 * k if k < 3 else 2_800
        amount = _cumulative(6_720, done, 2_800) - refunded
        res = _ret(
            base,
            sale,
            shift,
            f"w-{k}",
            [P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=step)],
            amount,
        )
        assert res.result["total"] == amount
        refunded += amount
    assert refunded == 6_720
    assert StockBalance.objects.get(product=lentils).qty_milli == 10_000
    _ok()


# ---------- 3-N1: ترتيب عكس التسعير بالتسلسل لا بالساعة ----------


def test_reprice_reverse_order_does_not_depend_on_device_clock(base, monkeypatch):
    owner, sugar = base["users"]["owner"], base["sugar"]
    job_a = reprice.apply(owner, {"all": True}, "percent", 100)  # 1,650
    real_now = timezone.now
    monkeypatch.setattr("django.utils.timezone.now", lambda: real_now() - dt.timedelta(hours=2))
    job_b = reprice.apply(owner, {"product_ids": [str(sugar.id)]}, "amount", 100)  # 1,750
    monkeypatch.setattr("django.utils.timezone.now", real_now)
    with pytest.raises(reprice.PricesChangedSince):
        reprice.reverse(owner, job_a)
    sugar.refresh_from_db()
    assert sugar.sale_price == 1_750
    assert reprice.reverse(owner, job_b) == 2
    assert reprice.reverse(owner, job_a) == 3
    sugar.refresh_from_db()
    assert sugar.sale_price == 1_500


# ---------- 3-N6: لا عكس كامل لفاتورة عليها مرتجع ----------


def test_reverse_sale_refused_after_a_partial_return(base):
    sale, shift = _carton_sale(base)
    line = sale.lines.get()
    _ret(
        base,
        sale,
        shift,
        "r1",
        [P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=1_000)],
        1_417,
    )
    with pytest.raises(InvalidDocument, match="مرتجع"):
        P.reverse_sale(base["users"]["owner"], sale.id, "غلط", "rev", shift_id=str(shift.id))
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 13_000
    assert Sale.objects.filter(reversal_of=sale).count() == 0
    _ok()


# ---------- 5-N1: رجوع الاستعادة حين تفشل التنحية نفسها ----------


@pytest.mark.parametrize("fail_on", ["store.db", "store.db-wal"])
def test_rollback_when_moving_aside_fails_keeps_wal_and_resumes_writes(
    live_store, monkeypatch, fail_on
):
    data = live_store["data"]
    held = sqlite3.connect(data / "store.db", isolation_level=None)
    held.execute("PRAGMA journal_mode=WAL")
    held.execute("INSERT INTO sales_sale VALUES ('d', 7)")
    real_move = shutil.move

    def failing_move(src, dst, *args, **kwargs):
        if Path(src).name == fail_on and ".restore-previous" in str(dst):
            raise OSError(errno.EACCES, "Permission denied")  # كما على Windows لملف مفتوح
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(restore.shutil, "move", failing_move)
    try:
        with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
            restore.restore_live(live_store["archive"], live_store["key"])
        assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999), ("d", 7)]
    finally:
        held.close()
    assert runtime.accepting_writes()
    assert not list(data.glob(".restore-previous-*")) and not (data / ".restore-staging").exists()
    assert (data / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"


# ---------- 5-N2: manifest بأنواع خاطئة ----------


def _rewrite_manifest(path: Path, mutate) -> None:
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        payload = zf.read("payload.bin")
    mutate(manifest)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("payload.bin", payload)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(backup_id=5),
        lambda m: m.update(store_id=["x"]),
        lambda m: m.update(store_name=7),
        lambda m: m.update(app_version=None),
        lambda m: m.update(nonce=""),
        lambda m: m.update(nonce="ab"),
        lambda m: m["kdf"].update(salt=""),
        lambda m: m["kdf"].update(salt="ab"),
        lambda m: m.update(kdf="argon2id"),
    ],
)
def test_manifest_with_wrong_types_or_lengths_is_rejected_cleanly(base, live_db, tmp_path, mutate):
    art = _make(base, live_db, tmp_path / "usb")
    _rewrite_manifest(Path(art.path), mutate)
    with pytest.raises(CorruptArchiveError):
        restore.inspect(Path(art.path))


def test_newer_imports_ignores_marker_without_backup_id(base, live_db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    m = restore.inspect(Path(art.path))
    broken = reader.reader_root("0" * 32)
    (broken / "store.db").write_bytes(b"x")
    (broken / reader.MARKER).write_text(json.dumps({"last_sequence": 999}), encoding="utf-8")
    assert reader.newer_imports(m) == []


def test_verify_archive_rejects_damaged_manifest(base, live_db, tmp_path):
    art = _make(base, live_db, tmp_path / "usb")
    assert retention.verify_archive(Path(art.path), art.sha256)
    _rewrite_manifest(Path(art.path), lambda m: m.update(nonce="00"))
    assert not retention.verify_archive(Path(art.path), art.sha256)


# ---------- الاحتفاظ: مجلد فيه عشرون نسخة ----------


def test_retention_with_twenty_copies_never_deletes_last_intact(base, live_db, tmp_path):
    dest = tmp_path / "usb"
    # ساعة ثابتة (إذن المالك كتابةً 2026-12-02): بالساعة الحقيقية كان يفشل كل جمعة لأن أقدم نسخة تقع
    # في السلة الأسبوعية الرابعة فتصير من الخطة؛ الشيفرة سليمة والتوقّعات كما هي
    now = timezone.make_aware(dt.datetime(2026, 11, 4, 12, 0))  # أربعاء ظهراً
    arts = []
    for i in range(20):
        when = now - dt.timedelta(days=i)
        arts.append(_backdate(_make(base, live_db, dest, now=when), when))
    # كل النسخ تالفة إلا الأقدم: لا يُحذف شيء
    for a in arts[:-1]:
        Path(a.path).write_bytes(b"garbage" * 50)
    out = retention.apply(dest, retention.Policy(7, 4, 3), now=now)
    assert out["deleted"] == 0 and out["skipped"] == "no_verified_keep"
    assert len(list(dest.iterdir())) == 20
    # كلها سليمة: تُطبَّق السياسة ولا تتجاوز 7+4+3، والأحدث محفوظة
    for a in arts:
        Path(a.path).unlink()
    arts = []
    for i in range(20):
        when = now - dt.timedelta(days=i)
        arts.append(_backdate(_make(base, live_db, dest, now=when), when))
    BackupArtifact.objects.filter(deleted_at__isnull=True).exclude(
        pk__in=[a.pk for a in arts]
    ).update(deleted_at=now)
    out = retention.apply(dest, retention.Policy(7, 4, 3), now=now)
    remaining = {p.name for p in dest.iterdir()}
    assert out["deleted"] >= 1 and len(remaining) <= 14
    assert Path(arts[0].path).name in remaining
    assert {Path(a.path).name for a in BackupArtifact.objects.filter(deleted_at__isnull=True)} == (
        remaining
    )
