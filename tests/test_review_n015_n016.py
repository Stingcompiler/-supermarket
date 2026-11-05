"""إصلاحات N-015 وN-016 (إعادة المراجعة الثانية). كُتبت لتفشل قبل الإصلاح (خطة المراجعة 6).

3-R1 خصم الفاتورة يدخل في قيمة المرتجع (توزيع تراكمي على البنود)؛ قيمة المرتجع المقترح من الخادم
(أمر `quote_sales_return` وAPI) تطابق الاعتماد؛ 3-R3 سجل تسعير بلا تسلسل أقدم من كل سجل مسلسل.
5-R1 تنحية الملفات في الاستعادة بإعادة التسمية فقط (لا نسخ ثم حذف)؛ 5-R2 manifest بحروف بديلة
منفردة أو JSON عميق أو مسار فيه NUL يُرفض بوضوح؛ علامات استيراد معطوبة لا تُسقط الفتح؛ استرداد
قاعدة نُحّيت ولم تُوضع بديلتها (قتل العملية في المنتصف).
"""

import datetime as dt
import errno
import json
import os
import zipfile
from pathlib import Path

import pytest
from django.utils import timezone

from backend.backup import reader, restore
from backend.backup.errors import BackupError, CorruptArchiveError
from backend.catalog import reprice
from backend.catalog.models import PriceHistory
from backend.core import runtime
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory.models import StockBalance
from backend.platform import paths
from backend.sales.models import Sale, SalesReturn
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument
from tests.test_backup import _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_review_gate3_fixes import NOW, _client, _shift

pytestmark = pytest.mark.django_db


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _sale(base, lines, discount, payments=None, customer=None):
    owner = base["users"]["owner"]
    shift = _shift(base)
    subtotal = sum(q * price // 1000 for _p, q, price in lines)
    total = subtotal - discount
    res = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[
                P.LineInput(product_id=str(p.id), qty_milli=q, unit_price=price)
                for p, q, price in lines
            ],
            payments=payments or [P.PaymentInput(method="cash", amount=total)],
            discount=discount,
            customer_id=str(customer.id) if customer else None,
        ),
        f"sale-{discount}-{len(lines)}",
        now=NOW,
    )
    return Sale.objects.get(pk=res.document_id), shift


def _ret(base, sale, shift, key, lines, **split):
    return P.post_sales_return(
        base["users"]["owner"],
        P.ReturnInput(
            sale_id=str(sale.id), lines=lines, reason="مرتجع", shift_id=str(shift.id), **split
        ),
        key,
        now=NOW,
    )


# ---------- 3-R1: خصم الفاتورة في قيمة المرتجع ----------


def test_return_amount_includes_invoice_discount_single_line(base):
    owner, sugar = base["users"]["owner"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 20_000, 1_000_000, "op")
    sale, shift = _sale(base, [(sugar, 10_000, 1_500)], discount=3_000)  # مدفوع 12,000
    line = sale.lines.get()
    half = [P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=5_000)]
    with pytest.raises(InvalidDocument, match="أجزاء التسوية"):
        _ret(base, sale, shift, "r-over", half, cash_refund=7_500)  # قيمة قبل الخصم
    res = _ret(base, sale, shift, "r-half", half, cash_refund=6_000)
    assert res.result["total"] == 6_000
    res2 = _ret(base, sale, shift, "r-rest", half, cash_refund=6_000)
    assert res2.result["total"] == 6_000
    assert sum(r.total for r in SalesReturn.objects.all()) == 12_000 == sale.total
    assert StockBalance.objects.get(product=sugar).qty_milli == 20_000
    _ok()


def test_return_amount_distributes_invoice_discount_across_lines(base):
    owner, sugar, lentils = base["users"]["owner"], base["sugar"], base["lentils"]
    P.post_opening_stock(owner, sugar.id, 20_000, 1_000_000, "op1")
    P.post_opening_stock(owner, lentils.id, 20_000, 2_000_000, "op2")
    # 15,000 + 24,000 = 39,000 بخصم 3,000 → 36,000؛ الحصص 13,846 و22,154 (أكبر البواقي)
    sale, shift = _sale(base, [(sugar, 10_000, 1_500), (lentils, 10_000, 2_400)], discount=3_000)
    s_line = sale.lines.get(product=sugar)
    l_line = sale.lines.get(product=lentils)
    r1 = _ret(
        base,
        sale,
        shift,
        "all-sugar",
        [P.ReturnLineInput(sale_line_id=str(s_line.id), qty_milli=10_000)],
        cash_refund=13_846,
    )
    assert r1.result["total"] == 13_846
    r2 = _ret(
        base,
        sale,
        shift,
        "all-lentils",
        [P.ReturnLineInput(sale_line_id=str(l_line.id), qty_milli=10_000)],
        cash_refund=22_154,
    )
    assert r2.result["total"] == 22_154
    assert 13_846 + 22_154 == sale.total == 36_000
    _ok()


def test_full_return_of_discounted_credit_sale_clears_the_debt_exactly(base):
    owner, sugar, customer = base["users"]["owner"], base["sugar"], base["customer"]
    P.post_opening_stock(owner, sugar.id, 20_000, 1_000_000, "op")
    # 6 عبوات × 1,500 = 9,000 بخصم 1,500 → دين 7,500
    sale, shift = _sale(
        base,
        [(sugar, 6_000, 1_500)],
        discount=1_500,
        payments=[P.PaymentInput(method="credit", amount=7_500)],
        customer=customer,
    )
    line = sale.lines.get()
    three = [P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=3_000)]
    res = _ret(base, sale, shift, "c-1", three, reduce_debt=3_750)
    assert res.result["total"] == 3_750
    res = _ret(base, sale, shift, "c-2", three, reduce_debt=3_750)
    assert res.result["total"] == 3_750
    customer.refresh_from_db()
    assert customer.receivable_balance == 0
    _ok()


# ---------- قيمة المرتجع المقترح من الخادم (تتبعها الواجهة) ----------


def test_quote_matches_posting_and_is_exposed_by_api(base):
    owner, lentils = base["users"]["owner"], base["lentils"]
    P.post_opening_stock(owner, lentils.id, 10_000, 2_000_000, "op")
    sale, shift = _sale(base, [(lentils, 300, 2_450)], discount=0)  # 735
    line = sale.lines.get()
    first = [P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=150)]
    q1 = P.quote_sales_return(sale.id, first)
    assert q1["total"] == 368 and q1["lines"][0]["amount"] == 368
    assert _ret(base, sale, shift, "q-1", first, cash_refund=q1["total"]).result["total"] == 368
    q2 = P.quote_sales_return(sale.id, first)
    assert q2["total"] == 367  # التراكمي: 735 − 368
    c = _client("owner", password="pw-owner")
    r = c.post(
        f"/api/sales/{sale.id}/return-quote/",
        {"lines": [{"sale_line_id": str(line.id), "qty_milli": 150}]},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content
    assert r.json()["total"] == 367 and r.json()["lines"][0]["base_qty_milli"] == 150
    info = c.get(f"/api/sales/{sale.id}/return-info/").json()
    assert info["lines"][0]["net_total"] == 735 and info["lines"][0]["refunded"] == 368
    assert _ret(base, sale, shift, "q-2", first, cash_refund=367).result["total"] == 367
    _ok()


# ---------- 3-R3: سجل بلا تسلسل أقدم من كل سجل مسلسل ----------


def test_unsequenced_history_counts_as_older_than_any_sequenced_job(base, monkeypatch):
    owner, sugar = base["users"]["owner"], base["sugar"]
    job_x = reprice.apply(owner, {"product_ids": [str(sugar.id)]}, "amount", 100)  # 1,600
    PriceHistory.objects.filter(bulk_job_id=job_x.id).update(
        sequence=None,
        changed_at=timezone.now() + dt.timedelta(hours=3),  # ما قبل الترحيل بساعة متقدمة
    )
    job_a = reprice.apply(owner, {"product_ids": [str(sugar.id)]}, "amount", 50)  # 1,650
    with pytest.raises(reprice.PricesChangedSince):
        reprice.reverse(owner, job_x)  # A المسلسلة لاحقة لها مهما قالت الساعة
    assert reprice.reverse(owner, job_a) == 2
    assert reprice.reverse(owner, job_x) == 2
    sugar.refresh_from_db()
    assert sugar.sale_price == 1_500


# ---------- 5-R1: التنحية بإعادة التسمية فقط ----------


def test_restore_never_falls_back_to_copying_when_rename_fails(live_store, monkeypatch):
    data = live_store["data"]
    (data / "media" / "extra.png").write_bytes(b"EXTRA")
    real_rename = os.rename

    def locked_media_rename(src, dst, *args, **kwargs):
        if Path(src).name == "media" and ".restore-previous" in str(dst):
            raise PermissionError(errno.EACCES, "Access is denied")  # ملف مفتوح على Windows
        return real_rename(src, dst, *args, **kwargs)

    monkeypatch.setattr(restore.os, "rename", locked_media_rename)
    monkeypatch.setattr(restore.os, "replace", locked_media_rename)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    assert sorted(p.name for p in (data / "media").iterdir()) == ["extra.png", "live.png"]
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999)]
    assert runtime.accepting_writes()
    assert not list(data.glob(".restore-previous-*")) and not (data / ".restore-staging").exists()


# ---------- 5-R2: manifest وملفات معطوبة تُرفض بوضوح ----------


def _rewrite_manifest(path: Path, mutate=None, raw: bytes | None = None) -> None:
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        payload = zf.read("payload.bin")
    if mutate:
        mutate(manifest)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "manifest.json",
            raw if raw is not None else json.dumps(manifest).encode("utf-8"),  # \\ud800 كهروب ASCII
        )
        zf.writestr("payload.bin", payload)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(app_version="1.0\ud800"),
        lambda m: m.update(store_name="\udc00متجر"),
        lambda m: m.update(created_at="2026\ud800"),
    ],
)
def test_manifest_with_lone_surrogates_is_rejected(base, live_db, tmp_path, mutate):
    art = _make(base, live_db, tmp_path / "usb")
    _rewrite_manifest(Path(art.path), mutate)
    with pytest.raises(CorruptArchiveError):
        restore.inspect(Path(art.path))


@pytest.mark.parametrize(
    "raw",
    [b"[" * 200_000 + b"]" * 200_000, b'{"format": "rafbackup/1", "n": ' + b"9" * 5000 + b"}"],
)
def test_manifest_too_deep_or_huge_number_is_rejected(base, live_db, tmp_path, raw):
    art = _make(base, live_db, tmp_path / "usb")
    _rewrite_manifest(Path(art.path), raw=raw)
    with pytest.raises(CorruptArchiveError):
        restore.inspect(Path(art.path))


def test_archive_path_with_nul_is_rejected(tmp_path):
    with pytest.raises(CorruptArchiveError):
        restore.inspect(tmp_path / "a\x00b.rafbackup")


def test_newer_imports_survives_mixed_and_binary_markers(base, live_db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    m = restore.inspect(Path(art.path))
    for i, marker in enumerate(
        [
            {"backup_id": "1" * 32, "store_id": m.store_id, "last_sequence": 900, "created_at": 5},
            {
                "backup_id": "2" * 32,
                "store_id": m.store_id,
                "last_sequence": 900,
                "created_at": "2099",
            },
            None,
        ]
    ):
        root = reader.reader_root(f"{i}" * 32)
        (root / "store.db").write_bytes(b"x")
        if marker is None:
            (root / reader.MARKER).write_bytes(b"\xff\xfe\x00garbage")
        else:
            (root / reader.MARKER).write_text(json.dumps(marker), encoding="utf-8")
    found = reader.newer_imports(m)
    assert {f["backup_id"] for f in found} == {"1" * 32, "2" * 32}
    assert all(isinstance(f["created_at"], str) for f in found)


# ---------- استرداد قاعدة نُحّيت ولم تُوضع بديلتها ----------


def test_recover_interrupted_restore_puts_the_moved_database_back(live_store):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    aside.mkdir()
    for name in ("store.db", "store.db-wal", "store.db-shm", "settings.json"):
        src = data / name
        if src.exists():
            os.rename(src, aside / name)
    os.rename(data / "media", aside / "media")
    (data / restore.IN_PROGRESS).write_text(json.dumps({"aside": aside.name}), encoding="utf-8")
    assert not paths.db_path().exists()
    assert restore.recover_interrupted() == "rolled_back"
    assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999)]
    assert (data / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    assert not aside.exists() and not (data / restore.IN_PROGRESS).exists()
    assert restore.recover_interrupted() == "clean"


def test_recover_interrupted_after_placement_keeps_the_side_folder(live_store):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000001"
    aside.mkdir()
    (aside / "store.db").write_bytes(b"old")
    (data / restore.IN_PROGRESS).write_text(json.dumps({"aside": aside.name}), encoding="utf-8")
    assert restore.recover_interrupted() == "kept_side_folder"  # القاعدة في مكانها: لا تُلمس
    assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999)]
    assert aside.exists() and not (data / restore.IN_PROGRESS).exists()
