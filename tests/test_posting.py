"""2أ.3 و2أ.4 و2أ.7: أوامر الاعتماد ودفتر الديون وإعادة بناء الأرصدة. أرقام معلومة مسبقاً."""

import datetime as dt

import pytest
from django.utils import timezone

from backend.cash.models import CashKind, CashMovement, Shift, ShiftStatus
from backend.core.management.commands.rebuild_balances import rebuild
from backend.core.models import AuditEvent, DocumentStatus, IdempotencyRecord
from backend.inventory.models import StockBalance, StockMovement
from backend.ledger.allocation import AllocationError
from backend.ledger.models import CustomerCredit, CustomerReceipt, ReceivableEntry
from backend.ledger.position import compute_position, statement
from backend.sales.models import BankStatus, Sale, SalePayment
from backend.services import posting as P
from backend.services.exceptions import (
    AlreadyReversed,
    CreditLimitExceeded,
    IdempotencyConflict,
    InsufficientStock,
    InvalidDocument,
    PermissionDeniedError,
    ShiftError,
)

pytestmark = pytest.mark.django_db

NOW = timezone.make_aware(dt.datetime(2026, 11, 2, 9, 0))


def _stock(base, product, qty, cost, key):
    return P.post_opening_stock(base["users"]["owner"], product.id, qty, cost, key)


def _shift(base, cash=5_000, key="shf-1"):
    res = P.open_shift(base["users"]["cashier"], cash, key, now=NOW)
    return Shift.objects.get(pk=res.document_id)


def _sale(base, shift, lines, payments, customer=None, key="sale-1", actor=None, **kw):
    data = P.SaleInput(
        shift_id=str(shift.id),
        lines=[P.LineInput(**ln) for ln in lines],
        payments=[P.PaymentInput(**p) for p in payments],
        customer_id=str(customer.id) if customer else None,
        **kw,
    )
    return P.post_sale(actor or base["users"]["cashier"], data, key, now=NOW)


def _assert_rebuild_matches():
    report = rebuild(apply=False)
    assert report["ok"], report


# ---------- الوردية ----------


def test_open_shift_once_and_idempotent(base):
    shift = _shift(base)
    assert shift.number == "SHF-000001" and shift.status == ShiftStatus.OPEN
    assert CashMovement.objects.get(shift=shift, kind=CashKind.OPENING).amount == 5_000
    with pytest.raises(ShiftError):
        P.open_shift(base["users"]["cashier"], 1, "shf-2")
    again = P.open_shift(base["users"]["cashier"], 5_000, "shf-1")
    assert again.replayed and again.document_id == shift.id
    with pytest.raises(IdempotencyConflict):
        P.open_shift(base["users"]["cashier"], 6_000, "shf-1")
    assert Shift.objects.count() == 1


def test_reports_role_cannot_sell_or_open_shift(base):
    with pytest.raises(PermissionDeniedError):
        P.open_shift(base["users"]["reports"], 0, "x")


# ---------- المخزون الافتتاحي ----------


def test_opening_stock_and_weighted_average(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op-1")
    _stock(base, base["sugar"], 5_000, 1_300_000, "op-2")
    bal = StockBalance.objects.get(product=base["sugar"])
    assert (bal.qty_milli, bal.avg_cost_milli) == (15_000, 1_100_000)
    with pytest.raises(InvalidDocument):
        _stock(base, base["sugar"], 1_500, 1_000_000, "op-3")  # غير موزون بكسر
    _stock(base, base["lentils"], 2_500, 2_000_000, "op-4")  # موزون بكسر مقبول
    with pytest.raises(PermissionDeniedError):
        P.post_opening_stock(base["users"]["cashier"], base["sugar"].id, 1_000, 1, "op-5")
    _assert_rebuild_matches()


# ---------- البيع ----------


def test_cash_sale_without_customer(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    res = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 3_000}],
        [{"method": "cash", "amount": 4_500}],
    )
    sale = Sale.objects.get(pk=res.document_id)
    assert sale.number == "SAL-000001" and sale.total == 4_500 and sale.status == "posted"
    line = sale.lines.get()
    assert (line.base_qty_milli, line.unit_price, line.cost_milli) == (3_000, 1_500, 1_000_000)
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 7_000
    assert StockMovement.objects.get(document_id=sale.id).qty_milli == -3_000
    assert CashMovement.objects.get(kind=CashKind.SALE_CASH).amount == 4_500
    assert not ReceivableEntry.objects.exists() and not CustomerReceipt.objects.exists()
    assert AuditEvent.objects.filter(action="sale.post", target_id=sale.id).exists()
    _assert_rebuild_matches()


def test_carton_unit_uses_factor_and_unit_price(base):
    _stock(base, base["sugar"], 30_000, 1_000_000, "op")
    shift = _shift(base)
    res = _sale(
        base,
        shift,
        [
            {
                "product_id": str(base["sugar"].id),
                "qty_milli": 2_000,
                "product_unit_id": str(base["sugar_carton"].id),
            }
        ],
        [{"method": "cash", "amount": 34_000}],
    )
    line = Sale.objects.get(pk=res.document_id).lines.get()
    assert (line.unit_factor_milli, line.base_qty_milli, line.total) == (12_000, 24_000, 34_000)
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 6_000


def test_mixed_sale_cash_bank_credit(base):
    """3 × 1,500 = 4,500: نقد 1,500، بنكك 1,000 معلّق، آجل 2,000."""
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    res = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 3_000}],
        [
            {"method": "cash", "amount": 1_500},
            {"method": "bank", "amount": 1_000, "reference": "BK-77", "received_by": "المالك"},
            {"method": "credit", "amount": 2_000},
        ],
        customer=cust,
    )
    assert res.result["debt_before"] == 0 and res.result["debt_after"] == 3_000
    entry = ReceivableEntry.objects.get()
    assert (entry.amount, entry.remaining) == (4_500, 3_000)  # النقد خُصِّص فوراً
    assert entry.due_date == (NOW + dt.timedelta(days=30)).date()
    receipt = CustomerReceipt.objects.get()
    assert (receipt.kind, receipt.amount, receipt.number) == ("sale_payment", 1_500, "RCT-000001")
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit, pos.pending_bank) == (3_000, 0, 1_000)
    cust.refresh_from_db()
    assert cust.receivable_balance == 3_000
    assert CashMovement.objects.filter(kind=CashKind.SALE_CASH).get().amount == 1_500
    _assert_rebuild_matches()


def test_credit_requires_customer_and_limit(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    with pytest.raises(InvalidDocument):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            [{"method": "credit", "amount": 1_500}],
        )
    # السقف 10,000: 8 وحدات آجل = 12,000 → رفض
    with pytest.raises(CreditLimitExceeded) as exc:
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 8_000}],
            [{"method": "credit", "amount": 12_000}],
            customer=base["customer"],
            key="s2",
        )
    assert exc.value.extra["debt_after"] == 12_000 and Sale.objects.count() == 0
    # بتفويض كاشير آخر؟ لا. بتفويض مدير: نعم
    with pytest.raises(CreditLimitExceeded):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 8_000}],
            [{"method": "credit", "amount": 12_000}],
            customer=base["customer"],
            key="s3",
            approved_by_id=str(base["users"]["cashier"].id),
        )
    res = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 8_000}],
        [{"method": "credit", "amount": 12_000}],
        customer=base["customer"],
        key="s4",
        approved_by_id=str(base["users"]["manager"].id),
    )
    assert res.result["approved_by"] == str(base["users"]["manager"].id)
    # الآجل معطّل للعميل
    base["customer"].credit_allowed = False
    base["customer"].save()
    with pytest.raises(CreditLimitExceeded):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            [{"method": "credit", "amount": 1_500}],
            customer=base["customer"],
            key="s5",
        )


def test_insufficient_stock_leaves_nothing(base):
    _stock(base, base["sugar"], 2_000, 1_000_000, "op")
    shift = _shift(base)
    before = (
        Sale.objects.count(),
        StockMovement.objects.count(),
        CashMovement.objects.count(),
        IdempotencyRecord.objects.count(),
        AuditEvent.objects.count(),
    )
    with pytest.raises(InsufficientStock) as exc:
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 3_000}],
            [{"method": "cash", "amount": 4_500}],
        )
    assert exc.value.extra == {
        "product_id": str(base["sugar"].id),
        "available": 2_000,
        "requested": 3_000,
    }
    after = (
        Sale.objects.count(),
        StockMovement.objects.count(),
        CashMovement.objects.count(),
        IdempotencyRecord.objects.count(),
        AuditEvent.objects.count(),
    )
    assert before == after
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 2_000


def test_payment_mismatch_and_bank_reference(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    with pytest.raises(InvalidDocument):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            [{"method": "cash", "amount": 1_000}],
        )
    with pytest.raises(InvalidDocument):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            [{"method": "bank", "amount": 1_500}],
            customer=base["customer"],
        )


def test_sale_idempotency(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    lines = [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}]
    first = _sale(base, shift, lines, [{"method": "cash", "amount": 1_500}], key="k")
    second = _sale(base, shift, lines, [{"method": "cash", "amount": 1_500}], key="k")
    assert second.replayed and second.document_id == first.document_id
    assert second.result == first.result
    assert (
        Sale.objects.count() == 1
        and StockBalance.objects.get(product=base["sugar"]).qty_milli == 9_000
    )
    with pytest.raises(IdempotencyConflict):
        _sale(base, shift, lines, [{"method": "cash", "amount": 1_500}], key="k", note="مختلف")
    assert Sale.objects.count() == 1


# ---------- بنكك ----------


def test_bank_confirm_extinguishes_debt_only_on_confirm(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "bank", "amount": 3_000, "reference": "BK-1"}],
        customer=base["customer"],
    )
    payment = SalePayment.objects.get()
    assert compute_position(base["customer"].id).receivable == 3_000
    with pytest.raises(PermissionDeniedError):
        P.confirm_bank_transfer(base["users"]["cashier"], payment.id, "confirmed", "c1")
    res = P.confirm_bank_transfer(base["users"]["manager"], payment.id, "confirmed", "c1", now=NOW)
    payment.refresh_from_db()
    assert payment.bank_status == BankStatus.CONFIRMED and res.result["receipt"] == "RCT-000001"
    pos = compute_position(base["customer"].id)
    assert (pos.receivable, pos.pending_bank) == (0, 0)
    with pytest.raises(InvalidDocument):
        P.confirm_bank_transfer(base["users"]["manager"], payment.id, "confirmed", "c2")
    _assert_rebuild_matches()


def test_bank_reject_keeps_debt(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "bank", "amount": 3_000, "reference": "BK-1"}],
        customer=base["customer"],
    )
    payment = SalePayment.objects.get()
    P.confirm_bank_transfer(base["users"]["owner"], payment.id, "rejected", "r1")
    pos = compute_position(base["customer"].id)
    assert (pos.receivable, pos.pending_bank) == (3_000, 0)
    assert not CustomerReceipt.objects.exists()


# ---------- التحصيل ----------


def test_receipt_fifo_then_credit(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    early = NOW - dt.timedelta(days=10)
    s1 = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "credit", "amount": 3_000}],
        customer=cust,
        key="a",
    )
    Sale.objects.filter(pk=s1.document_id)  # الأولى استحقاقها أبعد؟ نجعل الثانية أقدم
    s2 = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
        [{"method": "credit", "amount": 1_500}],
        customer=cust,
        key="b",
    )
    e1 = ReceivableEntry.objects.get(source_id=s1.document_id)
    e2 = ReceivableEntry.objects.get(source_id=s2.document_id)
    e2.due_date = early.date()
    e2.save()
    assert compute_position(cust.id).receivable == 4_500

    with pytest.raises(ShiftError):
        P.post_receipt(base["users"]["cashier"], cust.id, 2_500, "cash", "r1")
    res = P.post_receipt(
        base["users"]["cashier"], cust.id, 2_500, "cash", "r1", shift_id=shift.id, now=NOW
    )
    e1.refresh_from_db()
    e2.refresh_from_db()
    assert e2.remaining == 0 and e1.remaining == 2_000  # الأقدم استحقاقاً أولاً
    assert res.result["allocated"] == 2_500 and res.result["credit"] == 0
    assert CashMovement.objects.get(kind=CashKind.COLLECTION_CASH).amount == 2_500
    # سداد زائد: 3,000 على دين 2,000 → 1,000 رصيد مقدم، لا إيراد
    res2 = P.post_receipt(
        base["users"]["cashier"], cust.id, 3_000, "cash", "r2", shift_id=shift.id, now=NOW
    )
    assert res2.result["credit"] == 1_000
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit, pos.net) == (0, 1_000, -1_000)
    cust.refresh_from_db()
    assert (cust.receivable_balance, cust.credit_balance) == (0, 1_000)
    rows = statement(cust.id)
    assert [r["amount"] for r in rows] == [3_000, 1_500, -2_500, -3_000]
    assert rows[-1]["balance_after"] == -1_000
    _assert_rebuild_matches()


def test_manual_allocation_requires_supervisor_and_limits(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    s1 = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "credit", "amount": 3_000}],
        customer=cust,
        key="a",
    )
    e1 = ReceivableEntry.objects.get(source_id=s1.document_id)
    with pytest.raises(PermissionDeniedError):
        P.post_receipt(
            base["users"]["cashier"],
            cust.id,
            1_000,
            "bank",
            "m1",
            reference="x",
            manual_allocations=[(e1.id, 1_000)],
        )
    with pytest.raises(AllocationError):  # فوق المتاح
        P.post_receipt(
            base["users"]["manager"],
            cust.id,
            5_000,
            "bank",
            "m2",
            reference="x",
            manual_allocations=[(e1.id, 4_000)],
        )
    P.post_receipt(
        base["users"]["manager"],
        cust.id,
        1_000,
        "bank",
        "m3",
        reference="x",
        manual_allocations=[(e1.id, 1_000)],
    )
    e1.refresh_from_db()
    assert (
        e1.remaining == 2_000
        and not CashMovement.objects.filter(kind=CashKind.COLLECTION_CASH).exists()
    )


# ---------- العكس ----------


def test_reverse_sale_restores_stock_debt_and_refunds_cash(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    res = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 3_000}],
        [{"method": "cash", "amount": 1_500}, {"method": "credit", "amount": 3_000}],
        customer=cust,
    )
    sale = Sale.objects.get(pk=res.document_id)
    with pytest.raises(PermissionDeniedError):
        P.reverse_sale(base["users"]["cashier"], sale.id, "خطأ", "rv0", shift_id=shift.id)
    with pytest.raises(ShiftError):
        P.reverse_sale(base["users"]["manager"], sale.id, "خطأ", "rv0")
    rv = P.reverse_sale(
        base["users"]["manager"], sale.id, "خطأ في الفاتورة", "rv1", shift_id=shift.id, now=NOW
    )
    sale.refresh_from_db()
    reversal = Sale.objects.get(pk=rv.document_id)
    assert sale.status == DocumentStatus.REVERSED and reversal.reversal_of_id == sale.id
    assert reversal.total == -4_500 and reversal.lines.get().base_qty_milli == -3_000
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 10_000
    assert CashMovement.objects.get(kind=CashKind.REFUND).amount == -1_500
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (0, 0)
    assert CustomerReceipt.objects.filter(status=DocumentStatus.REVERSED).count() == 1
    with pytest.raises(AlreadyReversed):
        P.reverse_sale(base["users"]["manager"], sale.id, "مرة أخرى", "rv2", shift_id=shift.id)
    # التكرار بنفس المفتاح يعيد نفس المستند العكسي
    assert P.reverse_sale(
        base["users"]["manager"], sale.id, "خطأ في الفاتورة", "rv1", shift_id=shift.id
    ).replayed
    _assert_rebuild_matches()


def test_reverse_sale_blocked_after_later_collection(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    res = _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "credit", "amount": 3_000}],
        customer=cust,
    )
    P.post_receipt(base["users"]["cashier"], cust.id, 1_000, "cash", "r", shift_id=shift.id)
    with pytest.raises(InvalidDocument):
        P.reverse_sale(base["users"]["owner"], res.document_id, "خطأ", "rv", shift_id=shift.id)
    assert compute_position(cust.id).receivable == 2_000


def test_reverse_receipt_wrong_customer(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    cust = base["customer"]
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "credit", "amount": 3_000}],
        customer=cust,
    )
    rc = P.post_receipt(
        base["users"]["cashier"], cust.id, 4_000, "cash", "r", shift_id=shift.id, now=NOW
    )
    assert compute_position(cust.id).credit == 1_000
    rv = P.reverse_receipt(
        base["users"]["manager"], rc.document_id, "عميل خاطئ", "rr", shift_id=shift.id, now=NOW
    )
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (3_000, 0)
    assert CustomerReceipt.objects.get(pk=rv.document_id).amount == -4_000
    assert CashMovement.objects.get(kind=CashKind.REFUND).amount == -4_000
    assert CustomerCredit.objects.get().remaining == 0
    with pytest.raises(AlreadyReversed):
        P.reverse_receipt(base["users"]["manager"], rc.document_id, "x", "rr2", shift_id=shift.id)
    _assert_rebuild_matches()


# ---------- إغلاق الوردية ----------


def test_close_shift_expected_cash_and_summary(base):
    _stock(base, base["sugar"], 20_000, 1_000_000, "op")
    shift = _shift(base, cash=5_000)
    cust = base["customer"]
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "cash", "amount": 3_000}],
        key="a",
    )
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 4_000}],
        [
            {"method": "cash", "amount": 1_000},
            {"method": "bank", "amount": 2_000, "reference": "B"},
            {"method": "credit", "amount": 3_000},
        ],
        customer=cust,
        key="b",
    )
    P.post_receipt(base["users"]["cashier"], cust.id, 500, "cash", "r", shift_id=shift.id)
    P.post_receipt(base["users"]["manager"], cust.id, 700, "bank", "rb", reference="T")
    expected = 5_000 + 3_000 + 1_000 + 500  # البنكك والآجل خارج الدرج
    with pytest.raises(InvalidDocument):
        P.close_shift(base["users"]["cashier"], shift.id, expected - 100, "c1")
    with pytest.raises(PermissionDeniedError):
        other = base["users"]["cashier"].__class__.objects.create_user(
            "c2", "كاشير 2", base["roles"]["cashier"], "pw"
        )
        P.close_shift(other, shift.id, expected, "c-other")
    res = P.close_shift(
        base["users"]["cashier"], shift.id, expected - 100, "c1", reason="عجز 100", now=NOW
    )
    s = res.result
    assert s["expected_cash"] == expected and s["difference"] == -100
    assert (s["cash_sales"], s["collections_cash"], s["credit_sales"], s["bank_pending"]) == (
        4_000,
        500,
        3_000,
        2_000,
    )
    assert s["sales_total"] == 9_000 and s["sales_count"] == 2
    shift.refresh_from_db()
    assert shift.status == ShiftStatus.CLOSED and shift.close.summary == s
    with pytest.raises(ShiftError):
        _sale(
            base,
            shift,
            [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            [{"method": "cash", "amount": 1_500}],
            key="after-close",
        )
    assert P.close_shift(
        base["users"]["cashier"], shift.id, expected - 100, "c1", reason="عجز 100"
    ).replayed
    _assert_rebuild_matches()


# ---------- إعادة بناء الأرصدة ----------


def test_rebuild_detects_and_fixes_tampering(base):
    _stock(base, base["sugar"], 10_000, 1_000_000, "op")
    shift = _shift(base)
    _sale(
        base,
        shift,
        [{"product_id": str(base["sugar"].id), "qty_milli": 2_000}],
        [{"method": "credit", "amount": 3_000}],
        customer=base["customer"],
    )
    StockBalance.objects.filter(product=base["sugar"]).update(qty_milli=999)
    base["customer"].__class__.objects.filter(pk=base["customer"].pk).update(receivable_balance=1)
    report = rebuild(apply=False)
    assert (
        not report["ok"]
        and len(report["stock_mismatches"]) == 1
        and len(report["customer_mismatches"]) == 1
    )
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 999  # --check لا يصحّح
    report = rebuild(apply=True)
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 8_000
    base["customer"].refresh_from_db()
    assert base["customer"].receivable_balance == 3_000
    assert rebuild(apply=False)["ok"]
