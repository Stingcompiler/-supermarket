"""نقطة 3أ: الشراء والمرتجع ودفعات المورد والتسويات والجرد والتكلفة وإعادة التسعير."""

import datetime as dt

import pytest
from django.utils import timezone

from backend.accounts.models import UserPermission
from backend.cash.models import CashKind, CashMovement, Shift
from backend.catalog import reprice
from backend.catalog.models import BulkRepriceJob, PriceHistory
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory import costing
from backend.inventory.models import (
    Adjustment,
    InventoryCount,
    InventoryCountLine,
    StockBalance,
    StockMovement,
)
from backend.ledger.models import PayableEntry
from backend.ledger.payables import outstanding
from backend.parties.models import Supplier
from backend.purchases.models import (
    Purchase,
    PurchaseLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierPayment,
)
from backend.sales.models import Sale
from backend.services import posting as P
from backend.services.exceptions import (
    AlreadyReversed,
    InsufficientStock,
    InvalidDocument,
    PermissionDeniedError,
    ShiftError,
)

pytestmark = pytest.mark.django_db
NOW = timezone.make_aware(dt.datetime(2026, 11, 3, 10, 0))


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _purchase(base, lines, supplier=None):
    supplier = supplier or Supplier.objects.create(name="شركة كنانة")
    p = Purchase.objects.create(
        supplier=supplier, invoice_date=dt.date(2026, 11, 3), created_by=base["users"]["owner"]
    )
    for i, (product, unit, qty, cost) in enumerate(lines, 1):
        PurchaseLine.objects.create(
            purchase=p, line_no=i, product=product, product_unit=unit, qty_milli=qty, unit_cost=cost
        )
    return p


def _shift(base):
    return Shift.objects.get(pk=P.open_shift(base["users"]["owner"], 0, "shf").document_id)


def _sale(base, shift, product, qty, key, customer=None, approved=None, payments=None):
    total = qty * product.sale_price // 1000
    data = P.SaleInput(
        shift_id=str(shift.id),
        lines=[P.LineInput(product_id=str(product.id), qty_milli=qty)],
        payments=[P.PaymentInput(**p) for p in (payments or [{"method": "cash", "amount": total}])],
        customer_id=str(customer.id) if customer else None,
        approved_by_id=str(approved.id) if approved else None,
    )
    return P.post_sale(base["users"]["owner"], data, key, now=NOW)


# ---------- الشراء والتكلفة ----------


def test_costing_unit_math():
    assert costing.purchase_unit_cost_milli(15_000, 12_000) == 1_250_000
    assert costing.purchase_unit_cost_milli(1_000, 1_000) == 1_000_000
    bal = costing.remove_at_cost(costing.Balance(22_000, 1_136_364), 12_000, 1_250_000)
    # (22×1,136.364 − 12×1,250) / 10 = 1,000.0008 → 1,000.001: بقايا تقريب المتوسط المخزَّن
    # (1,136.3636… قُرّب لأعلى)، وهي جزء من الألف من الجنيه ولا تتراكم بغير حد
    assert bal == costing.Balance(10_000, 1_000_001)


def test_purchase_by_carton_updates_average_and_payable(base):
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")  # 10 عبوات بـ1,000
    p = _purchase(
        base, [(base["sugar"], base["sugar_carton"], 1_000, 15_000)]
    )  # كرتونة 12 بـ15,000
    res = P.post_purchase(owner, p.id, "pur-1", now=NOW)
    p.refresh_from_db()
    assert p.status == "posted" and p.number == "PUR-000001" and p.total == 15_000
    bal = StockBalance.objects.get(product=base["sugar"])
    # (10×1,000 + 12×1,250) / 22 = 25,000/22 = 1,136.364
    assert (bal.qty_milli, bal.avg_cost_milli) == (22_000, 1_136_364)
    move = StockMovement.objects.get(document_id=p.id)
    assert (move.qty_milli, move.cost_milli, move.kind) == (12_000, 1_250_000, "purchase")
    entry = PayableEntry.objects.get()
    assert (entry.amount, entry.remaining, entry.kind) == (15_000, 15_000, "purchase")
    p.supplier.refresh_from_db()
    assert p.supplier.payable_balance == 15_000 and res.result["payable"] == 15_000
    assert P.post_purchase(owner, p.id, "pur-1").replayed
    with pytest.raises(InvalidDocument):
        P.post_purchase(owner, p.id, "pur-2")  # لم تعد مسودة
    _ok()


def test_old_sale_profit_fixed_after_cost_change(base):
    """بوابة المرحلة 3: تغيير سعر الشراء لاحقاً لا يغيّر تكلفة مستند بيع معتمد."""
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    sale = Sale.objects.get(pk=_sale(base, shift, base["sugar"], 4_000, "s1").document_id)
    line = sale.lines.get()
    assert line.cost_milli == 1_000_000 and line.cost_provisional is False
    profit_before = line.total - line.base_qty_milli * line.cost_milli // 1_000_000
    p = _purchase(base, [(base["sugar"], None, 10_000, 1_600)])  # سعر شراء جديد 1,600
    P.post_purchase(owner, p.id, "pur")
    assert (
        StockBalance.objects.get(product=base["sugar"]).avg_cost_milli == 1_375_000
    )  # (6×1000+10×1600)/16
    line.refresh_from_db()
    assert line.cost_milli == 1_000_000
    assert line.total - line.base_qty_milli * line.cost_milli // 1_000_000 == profit_before
    # البيع التالي يحمل المتوسط الجديد
    sale2 = Sale.objects.get(pk=_sale(base, shift, base["sugar"], 1_000, "s2").document_id)
    assert sale2.lines.get().cost_milli == 1_375_000
    _ok()


def test_purchase_return_at_receipt_cost_and_limits(base):
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    p = _purchase(base, [(base["sugar"], base["sugar_carton"], 1_000, 15_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    ret = PurchaseReturn.objects.create(purchase=p, reason="تالف", created_by=owner)
    PurchaseReturnLine.objects.create(purchase_return=ret, purchase_line=pl, qty_milli=1_000)
    res = P.post_purchase_return(owner, ret.id, "ret-1", now=NOW)
    assert res.result["total"] == 15_000 and res.result["payable"] == 0
    bal = StockBalance.objects.get(product=base["sugar"])
    # الكمية كما قبل الشراء؛ المتوسط يحمل جزءاً من الألف من بقايا تقريب المتوسط المخزَّن
    assert (bal.qty_milli, bal.avg_cost_milli) == (10_000, 1_000_001)
    assert StockMovement.objects.get(kind="purchase_return").cost_milli == 1_250_000
    assert list(PayableEntry.objects.values_list("remaining", flat=True).order_by("sequence")) == [
        15_000,
        -15_000,
    ]
    # لا رد فوق المستلم
    ret2 = PurchaseReturn.objects.create(purchase=p, reason="x", created_by=owner)
    PurchaseReturnLine.objects.create(purchase_return=ret2, purchase_line=pl, qty_milli=1_000)
    with pytest.raises(InvalidDocument) as exc:
        P.post_purchase_return(owner, ret2.id, "ret-2")
    assert exc.value.extra["available"] == 0
    _ok()


def test_supplier_payment_fifo_cash_and_limits(base):
    owner = base["users"]["owner"]
    supplier = Supplier.objects.create(name="م")
    p1 = _purchase(base, [(base["sugar"], None, 2_000, 1_000)], supplier)  # 2,000
    p2 = _purchase(base, [(base["sugar"], None, 3_000, 1_000)], supplier)  # 3,000
    P.post_purchase(owner, p1.id, "a")
    P.post_purchase(owner, p2.id, "b")
    PayableEntry.objects.filter(source_id=p2.id).update(
        due_date=dt.date(2026, 1, 1)
    )  # p2 أقدم استحقاقاً
    assert outstanding(supplier.id) == 5_000
    shift = _shift(base)
    pay = SupplierPayment.objects.create(
        supplier=supplier, amount=3_500, method="cash", created_by=owner
    )
    with pytest.raises(ShiftError):  # الدفع النقدي يحتاج وردية
        P.post_supplier_payment(owner, pay.id, "pay-x")
    res = P.post_supplier_payment(owner, pay.id, "pay-1", shift_id=shift.id, now=NOW)
    assert res.result["payable"] == 1_500
    remaining = {e.source_id: e.remaining for e in PayableEntry.objects.all()}
    assert remaining[p2.id] == 0 and remaining[p1.id] == 1_500  # الأقدم استحقاقاً أولاً
    assert CashMovement.objects.get(kind=CashKind.SUPPLIER_PAYMENT).amount == -3_500
    too_much = SupplierPayment.objects.create(
        supplier=supplier, amount=2_000, method="bank", reference="T", created_by=owner
    )
    with pytest.raises(InvalidDocument) as exc:
        P.post_supplier_payment(owner, too_much.id, "pay-2")
    assert exc.value.extra["outstanding"] == 1_500
    no_ref = SupplierPayment.objects.create(
        supplier=supplier, amount=100, method="bank", created_by=owner
    )
    with pytest.raises(InvalidDocument):
        P.post_supplier_payment(owner, no_ref.id, "pay-3")
    # الدفعة النقدية خرجت من الدرج: المتوقع 0 − 3,500
    assert sum(m.amount for m in CashMovement.objects.filter(shift=shift)) == -3_500
    _ok()


# ---------- التسويات والجرد ----------


def test_adjustment_post_and_reverse(base):
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    adj = Adjustment.objects.create(
        product=base["sugar"], qty_milli=-3_000, reason="damaged", created_by=owner
    )
    res = P.post_adjustment(owner, adj.id, "adj-1", now=NOW)
    assert res.result["number"] == "ADJ-000001"
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 7_000
    adj.refresh_from_db()
    assert adj.status == "posted" and adj.cost_milli == 1_000_000
    rev = P.reverse_adjustment(owner, adj.id, "خطأ في الإدخال", "adj-r", now=NOW)
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 10_000
    adj.refresh_from_db()
    assert (
        adj.status == "reversed" and Adjustment.objects.get(pk=rev.document_id).qty_milli == 3_000
    )
    with pytest.raises(AlreadyReversed):
        P.reverse_adjustment(owner, adj.id, "مرة أخرى", "adj-r2")
    big = Adjustment.objects.create(
        product=base["sugar"], qty_milli=-20_000, reason="lost", created_by=owner
    )
    with pytest.raises(InsufficientStock):
        P.post_adjustment(owner, big.id, "adj-3")
    _ok()


def test_count_locks_sales_then_posts_differences(base):
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 20_000, 1_000_000, "op")
    P.post_opening_stock(owner, base["lentils"].id, 5_000, 2_000_000, "op2")
    shift = _shift(base)
    count = InventoryCount.objects.create(reference_at=NOW, reference_sequence=0, created_by=owner)
    sugar_line = InventoryCountLine.objects.create(
        count=count, product=base["sugar"], system_qty_milli=20_000
    )
    InventoryCountLine.objects.create(count=count, product=base["lentils"], system_qty_milli=5_000)
    with pytest.raises(InvalidDocument, match="جلسة جرد"):
        _sale(base, shift, base["sugar"], 1_000, "blocked")
    with pytest.raises(InvalidDocument, match="لا بنود معدودة"):
        P.post_inventory_count(owner, count.id, "cnt-0")
    sugar_line.counted_qty_milli = 18_000
    sugar_line.reason = "damaged"
    sugar_line.save()
    res = P.post_inventory_count(owner, count.id, "cnt-1", now=NOW)
    assert res.result["number"] == "CNT-000001"
    assert res.result["adjustments"] == [
        {"product": "سكر 1 كجم", "diff_milli": -2_000, "number": "ADJ-000001"}
    ]
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 18_000
    assert (
        StockBalance.objects.get(product=base["lentils"]).qty_milli == 5_000
    )  # غير معدود: لا تغيير
    adj = Adjustment.objects.get()
    assert adj.count_line_id == sugar_line.id and adj.reason == "damaged" and adj.status == "posted"
    count.refresh_from_db()
    assert count.status == "posted"
    _sale(base, shift, base["sugar"], 1_000, "after")  # القفل زال
    assert P.post_inventory_count(owner, count.id, "cnt-1").replayed
    _ok()


# ---------- الرصيد السالب ----------


def test_negative_stock_requires_setting_and_approval(base):
    owner, manager = base["users"]["owner"], base["users"]["manager"]
    P.post_opening_stock(owner, base["sugar"].id, 1_000, 1_000_000, "op")
    shift = _shift(base)
    with pytest.raises(InsufficientStock):
        _sale(base, shift, base["sugar"], 3_000, "n1", approved=manager)  # الإعداد معطّل
    base["store"].allow_negative_stock = True
    base["store"].save()
    with pytest.raises(InsufficientStock):
        _sale(base, shift, base["sugar"], 3_000, "n2")  # بلا اعتماد
    res = _sale(base, shift, base["sugar"], 3_000, "n3", approved=manager)
    line = Sale.objects.get(pk=res.document_id).lines.get()
    assert line.cost_provisional is True and line.cost_milli == 1_000_000
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == -2_000
    # الاستلام التالي يعيد المتوسط إلى تكلفة الاستلام
    p = _purchase(base, [(base["sugar"], None, 5_000, 1_200)])
    P.post_purchase(owner, p.id, "pur")
    bal = StockBalance.objects.get(product=base["sugar"])
    assert (bal.qty_milli, bal.avg_cost_milli) == (3_000, 1_200_000)
    _ok()


# ---------- إعادة التسعير الجمعي ----------


def test_reprice_preview_apply_reverse(base):
    owner = base["users"]["owner"]
    sugar, lentils, carton = base["sugar"], base["lentils"], base["sugar_carton"]
    changes = reprice.preview({"all": True}, "percent", 100, rounding=50)  # +10% لأقرب 50
    by = {(c.product_id, c.unit_id): c for c in changes}
    assert by[(str(sugar.id), None)].new_price == 1_650  # 1,500 → 1,650
    assert by[(str(sugar.id), str(carton.id))].new_price == 18_700  # 17,000 → 18,700
    assert by[(str(lentils.id), None)].new_price == 2_650  # 2,640 → 2,650
    with pytest.raises(reprice.RepriceError):
        reprice.preview({"all": True}, "percent", 0)
    with pytest.raises(reprice.RepriceError):
        reprice.preview({}, "percent", 100)
    assert reprice.compute_price(100, "amount", 50, 0, factor_milli=12_000) == 700  # مبلغ × المعامل
    assert reprice.compute_price(10, "percent", -990, 0) == 1  # لا يقل عن 1

    job = reprice.apply(
        owner, {"product_ids": [str(sugar.id)]}, "percent", 100, 50, note="رفع المورد"
    )
    sugar.refresh_from_db()
    carton.refresh_from_db()
    lentils.refresh_from_db()
    assert (sugar.sale_price, carton.sale_price, lentils.sale_price) == (1_650, 18_700, 2_400)
    assert (
        job.changes == 2
        and PriceHistory.objects.filter(bulk_job_id=job.id, source="bulk").count() == 2
    )
    # تعديل فردي بعد العملية ثم العكس: العكس يعيد ما قبل العملية ويسجّل ما كان قائماً
    sugar.sale_price = 1_700
    sugar.save()
    restored = reprice.reverse(owner, job, reason="تراجع المورد")
    assert restored == 2
    sugar.refresh_from_db()
    carton.refresh_from_db()
    assert (sugar.sale_price, carton.sale_price) == (1_500, 17_000)
    rev = PriceHistory.objects.filter(
        bulk_job_id=job.id, source="bulk_reversal", product_unit__isnull=True
    ).get()
    assert (rev.old_price, rev.new_price) == (1_700, 1_500)
    assert BulkRepriceJob.objects.get(pk=job.pk).status == "reversed"
    with pytest.raises(reprice.RepriceError):
        reprice.reverse(owner, job)
    with pytest.raises(reprice.RepriceError, match="لا تغيير"):
        # +0.1% مع تقريب لأقرب 100: 2,400 → 2,402.4 → 2,400 (لا تغيير)
        reprice.apply(owner, {"product_ids": [str(lentils.id)]}, "percent", 1, 100)


# ---------- الصلاحيات في أوامر الاعتماد ----------


def test_posting_uses_permission_matrix_with_delegation(base):
    owner, cashier = base["users"]["owner"], base["users"]["cashier"]
    p = _purchase(base, [(base["sugar"], None, 1_000, 1_000)])
    with pytest.raises(PermissionDeniedError) as exc:
        P.post_purchase(cashier, p.id, "x")
    assert exc.value.extra["permission"] == "purchase.manage"
    UserPermission.objects.create(
        user=cashier, permission_id="purchase.manage", granted=True, granted_by=owner
    )
    assert P.post_purchase(cashier, p.id, "y").result["number"] == "PUR-000001"
    # سحب صلاحية افتراضية يمنع البيع حتى لو كان الدور يسمح
    UserPermission.objects.create(
        user=cashier, permission_id="sale.post", granted=False, granted_by=owner
    )
    with pytest.raises(PermissionDeniedError):
        P.post_receipt(cashier, base["customer"].id, 100, "bank", "r", reference="x")
