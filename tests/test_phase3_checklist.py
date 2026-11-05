"""قائمة فحص بوابة المرحلة 3 (خطة المراجعة 3.2): الاختبارات الإلزامية التي لم تكن في المستودع.

ثلاثة استلامات وبيعان بأرقام محسوبة يدوياً؛ بيع عبوة واحدة؛ المعامل محفوظ وقت الاعتماد؛
المعاينة = النتيجة كاملة؛ `+` في أول خلية الاستيراد؛ والتكلفة لا تظهر في سجل العمليات
بلا `cost.view`.
"""

import datetime as dt

import pytest
from django.test import Client

from backend.cash.models import Shift
from backend.catalog import reprice
from backend.catalog.models import PriceHistory, Product, ProductUnit
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory.models import StockBalance, StockMovement
from backend.parties.models import Supplier
from backend.purchases.models import Purchase, PurchaseLine
from backend.sales.models import Sale, SalesReturnLine
from backend.services import posting as P
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db

NOW = dt.datetime(2026, 11, 5, 10, 0, tzinfo=dt.UTC)


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _receive(base, product, unit, qty_milli, unit_cost, key):
    p = Purchase.objects.create(
        supplier=Supplier.objects.get_or_create(name="المورد")[0],
        invoice_date=dt.date(2026, 11, 3),
        created_by=base["users"]["owner"],
    )
    PurchaseLine.objects.create(
        purchase=p,
        line_no=1,
        product=product,
        product_unit=unit,
        qty_milli=qty_milli,
        unit_cost=unit_cost,
    )
    return P.post_purchase(base["users"]["owner"], p.id, key)


def _shift(base):
    return Shift.objects.get(pk=P.open_shift(base["users"]["owner"], 0, "shf").document_id)


def _sell(base, shift, product, qty_milli, key, unit=None, price=None):
    price = price if price is not None else (unit.sale_price if unit else product.sale_price)
    total = qty_milli * price // 1000
    res = P.post_sale(
        base["users"]["owner"],
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[
                P.LineInput(
                    product_id=str(product.id),
                    qty_milli=qty_milli,
                    product_unit_id=str(unit.id) if unit else None,
                )
            ],
            payments=[P.PaymentInput(method="cash", amount=total)],
        ),
        key,
        now=NOW,
    )
    return Sale.objects.get(pk=res.document_id)


def _client(username="owner", password="pw-owner"):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": username, "password": password},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content
    return c


# ---------- المتوسط المرجّح: ثلاثة استلامات بأسعار مختلفة وبيعان ----------


def test_weighted_average_three_receipts_two_sales_hand_computed(base):
    """العدس بالكيلو (التكلفة بالألف من الجنيه لكل كيلو):

    استلام 10 كجم × 1,000 → 10 كجم بمتوسط 1,000.000
    استلام 5 كجم × 1,300 → (10×1,000 + 5×1,300) ÷ 15 = 16,500 ÷ 15 = 1,100.000
    بيع 4 كجم → تكلفة البيع 1,100.000؛ الباقي 11 كجم بمتوسط 1,100.000
    استلام 6 كجم × 1,500 → (11×1,100 + 6×1,500) ÷ 17 = 21,100 ÷ 17 = 1,241.176 (نصف لأعلى)
    بيع 7 كجم → تكلفة البيع 1,241.176؛ الباقي 10 كجم بمتوسط 1,241.176
    """
    lentils = base["lentils"]
    _receive(base, lentils, None, 10_000, 1_000, "r1")
    _receive(base, lentils, None, 5_000, 1_300, "r2")
    bal = StockBalance.objects.get(product=lentils)
    assert (bal.qty_milli, bal.avg_cost_milli) == (15_000, 1_100_000)
    shift = _shift(base)
    s1 = _sell(base, shift, lentils, 4_000, "s1")
    assert s1.lines.get().cost_milli == 1_100_000
    _receive(base, lentils, None, 6_000, 1_500, "r3")
    bal.refresh_from_db()
    assert (bal.qty_milli, bal.avg_cost_milli) == (17_000, 1_241_176)
    s2 = _sell(base, shift, lentils, 7_000, "s2")
    assert s2.lines.get().cost_milli == 1_241_176
    bal.refresh_from_db()
    assert (bal.qty_milli, bal.avg_cost_milli) == (10_000, 1_241_176)
    # ربح البيعين بالأرقام اليدوية: (2,400 − 1,100) × 4 = 5,200؛ (2,400 − 1,241.176) × 7 = 8,111.768
    assert 4 * (2_400_000 - s1.lines.get().cost_milli) == 5_200_000
    assert 7 * (2_400_000 - s2.lines.get().cost_milli) == 8_111_768
    _ok()


# ---------- كرتونة 12: بيع عبوة واحدة، والمعامل محفوظ وقت الاعتماد ----------


def test_carton_purchase_then_single_pack_sale(base):
    sugar, carton = base["sugar"], base["sugar_carton"]
    _receive(base, sugar, carton, 2_000, 12_000, "pur")
    assert StockBalance.objects.get(product=sugar).qty_milli == 24_000
    shift = _shift(base)
    sale = _sell(base, shift, sugar, 1_000, "one-pack")
    line = sale.lines.get()
    assert (line.qty_milli, line.base_qty_milli, line.unit_factor_milli) == (1_000, 1_000, 1_000)
    assert StockBalance.objects.get(product=sugar).qty_milli == 23_000
    mv = StockMovement.objects.filter(document_id=sale.id).get()
    assert mv.qty_milli == -1_000
    _ok()


def test_unit_factor_changed_after_posting_leaves_documents_unchanged(base):
    sugar, carton = base["sugar"], base["sugar_carton"]
    _receive(base, sugar, carton, 2_000, 12_000, "pur")
    shift = _shift(base)
    sale = _sell(base, shift, sugar, 1_000, "carton-sale", unit=carton)
    line = sale.lines.get()
    assert (line.unit_factor_milli, line.base_qty_milli) == (12_000, 12_000)
    ProductUnit.objects.filter(pk=carton.pk).update(factor_milli=24_000)  # الكرتونة صارت 24
    line.refresh_from_db()
    assert (line.unit_factor_milli, line.base_qty_milli) == (12_000, 12_000)
    assert PurchaseLine.objects.get().unit_factor_milli == 12_000
    # مرتجع الكرتونة المباعة يعيد 12 عبوة كما بيعت لا 24
    P.post_sales_return(
        base["users"]["owner"],
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=[P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=1_000)],
            reason="تالف",
            cash_refund=17_000,
            shift_id=str(shift.id),
        ),
        "ret",
        now=NOW,
    )
    assert SalesReturnLine.objects.get().base_qty_milli == 12_000
    assert StockBalance.objects.get(product=sugar).qty_milli == 24_000
    _ok()


# ---------- إعادة التسعير: المعاينة = النتيجة كاملة ----------


def test_reprice_preview_equals_result_for_every_price(base):
    Product.objects.create(sku="OIL", name_ar="زيت", base_unit=base["piece"], sale_price=4_250)
    preview = reprice.preview({"all": True}, "percent", 73, rounding=50)
    expected = {(c.product_id, c.unit_id): (c.old_price, c.new_price) for c in preview}
    assert len(expected) >= 4
    job = reprice.apply(base["users"]["owner"], {"all": True}, "percent", 73, rounding=50)
    assert job.changes == len(expected)
    for (pid, uid), (old, new) in expected.items():
        current = (
            ProductUnit.objects.get(pk=uid).sale_price
            if uid
            else Product.objects.get(pk=pid).sale_price
        )
        assert current == new, (pid, uid)
        h = PriceHistory.objects.get(
            bulk_job_id=job.id, source="bulk", product_id=pid, product_unit_id=uid
        )
        assert (h.old_price, h.new_price) == (old, new)
    assert PriceHistory.objects.filter(bulk_job_id=job.id).count() == len(expected)


# ---------- الاستيراد: `+` و`@` و`-` في أول الخلية ----------


def test_csv_import_rejects_formula_prefixes_plus_at_minus(base):
    header = (
        "sku,name_ar,unit,sale_price,is_weighed,barcode,category,opening_qty,opening_cost,"
        "reorder_level"
    )
    rows = [
        "OK1,صنف سليم,عبوة,100,0,,,,,",
        "PLUS1,+SUM(A1:A9),عبوة,100,0,,,,,",
        "AT1,@cmd,عبوة,100,0,,,,,",
        "MINUS1,-2+3,عبوة,100,0,,,,,",
        "+CMD,اسم,عبوة,100,0,,,,,",
    ]
    before = Product.objects.count()
    r = (
        _client()
        .post(
            "/api/import/products/preview/",
            {"csv": header + "\n" + "\n".join(rows) + "\n"},
            content_type="application/json",
        )
        .json()
    )
    status = {row["line"]: row["status"] for row in r["rows"]}
    assert status == {2: "valid", 3: "error", 4: "error", 5: "error", 6: "error"}
    assert Product.objects.count() == before


# ---------- 3-5: التكلفة لا تظهر في سجل العمليات بلا cost.view ----------


def test_audit_log_hides_cost_from_users_without_cost_view(base):
    sugar, carton = base["sugar"], base["sugar_carton"]
    P.post_opening_stock(base["users"]["owner"], base["lentils"].id, 5_000, 1_900_000, "op")
    _receive(base, sugar, carton, 1_000, 12_345, "pur")
    owner = _client().get("/api/audit/").json()["results"]
    manager = _client("manager", "pw-manager").get("/api/audit/").json()["results"]
    by_owner = {e["action"]: e["payload"] for e in owner}
    by_manager = {e["action"]: e["payload"] for e in manager}
    assert by_owner["purchase.post"]["total"] == 12_345
    assert by_owner["stock.opening"]["cost_milli"] == 1_900_000
    for action in ("purchase.post", "stock.opening"):
        text = str(by_manager[action])
        assert "12345" not in text and "1900000" not in text, (action, text)
    assert by_manager["stock.opening"]["qty_milli"] == 5_000  # الكمية ليست تكلفة
    assert all(
        e.get("cost_hidden") for e in manager if e["action"] in ("purchase.post", "stock.opening")
    )
