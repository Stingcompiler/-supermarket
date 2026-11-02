"""4أ: الرصيد المقدم، الإعفاء، الأرصدة الافتتاحية، المرتجعات بكل حالاتها، أعمار الدين،
وسيناريوهات القسم 11.
"""

import datetime as dt

import pytest
from django.utils import timezone

from backend.accounts.models import UserPermission
from backend.cash.models import CashKind, CashMovement, Shift
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory.models import StockBalance, StockMovement
from backend.ledger import aging
from backend.ledger.models import CustomerCredit, CustomerReceipt, OpeningBalance, ReceivableEntry
from backend.ledger.position import compute_position, statement
from backend.parties.models import Customer, Supplier
from backend.sales.models import Sale, SalePayment, SalesReturn
from backend.services import posting as P
from backend.services.exceptions import InvalidDocument, PermissionDeniedError, ShiftError

pytestmark = pytest.mark.django_db
NOW = timezone.make_aware(dt.datetime(2026, 11, 3, 10, 0))


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _seed(base, qty=20_000, cost=1_000_000):
    P.post_opening_stock(base["users"]["owner"], base["sugar"].id, qty, cost, "op")
    return Shift.objects.get(pk=P.open_shift(base["users"]["cashier"], 5_000, "shf").document_id)


def _sale(base, shift, qty, payments, key, customer=None, use_credit=False, actor=None):
    data = P.SaleInput(
        shift_id=str(shift.id),
        lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=qty)],
        payments=[P.PaymentInput(**p) for p in payments],
        customer_id=str(customer.id) if customer else None,
        use_credit=use_credit,
    )
    return Sale.objects.get(
        pk=P.post_sale(actor or base["users"]["cashier"], data, key, now=NOW).document_id
    )


def _return(base, sale, qty, key, actor=None, shift=None, **settle):
    line = sale.lines.get()
    data = P.ReturnInput(
        sale_id=str(sale.id),
        lines=[P.ReturnLineInput(sale_line_id=str(line.id), qty_milli=qty)],
        reason="مرتجع اختبار",
        shift_id=str(shift.id) if shift else None,
        **settle,
    )
    return P.post_sales_return(actor or base["users"]["manager"], data, key, now=NOW)


# ---------- القسم 11: سداد جزئي ← مرتجع ← دفعة زائدة ----------


def test_partial_payment_then_return_then_overpayment(base):
    cust, cashier = base["customer"], base["users"]["cashier"]
    shift = _seed(base)
    sale = _sale(base, shift, 6_000, [{"method": "credit", "amount": 9_000}], "s1", customer=cust)
    P.post_receipt(cashier, cust.id, 4_000, "cash", "r1", shift_id=shift.id, now=NOW)
    assert compute_position(cust.id).receivable == 5_000
    # مرتجع وحدة واحدة (1,500) يخفّض الدين غير المسدَّد
    res = _return(base, sale, 1_000, "ret1", reduce_debt=1_500)
    assert res.result["total"] == 1_500
    assert compute_position(cust.id).receivable == 3_500
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 15_000
    assert StockMovement.objects.get(kind="sale_return").cost_milli == 1_000_000
    # دفعة زائدة 6,000 على دين 3,500 → رصيد مقدم 2,500 لا إيراد
    P.post_receipt(cashier, cust.id, 6_000, "cash", "r2", shift_id=shift.id, now=NOW)
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (0, 2_500)
    rows = statement(cust.id)
    assert [r["amount"] for r in rows] == [9_000, -4_000, -1_500, -6_000]
    assert rows[-1]["balance_after"] == -2_500
    kinds = [r.kind for r in CustomerReceipt.objects.order_by("sequence")]
    assert kinds == ["collection", "return_credit_note", "collection"]
    # الدرج: 5,000 + 4,000 + 6,000 (لا نقد خرج؛ المرتجع خفّض ديناً)
    assert sum(m.amount for m in CashMovement.objects.filter(shift=shift)) == 15_000
    _ok()


# ---------- المرتجعات بكل حالاتها ----------


def test_return_paid_invoice_cash_refund_requires_shift_and_paid_part(base):
    cust, manager = base["customer"], base["users"]["manager"]
    shift = _seed(base)
    sale = _sale(base, shift, 4_000, [{"method": "cash", "amount": 6_000}], "s1", customer=cust)
    with pytest.raises(ShiftError):
        _return(base, sale, 2_000, "r0", cash_refund=3_000)
    with pytest.raises(InvalidDocument, match="لا تساوي"):
        _return(base, sale, 2_000, "r1", shift=shift, cash_refund=1_000)
    res = _return(base, sale, 2_000, "r2", shift=shift, cash_refund=2_000, customer_credit=1_000)
    assert res.result["total"] == 3_000
    assert CashMovement.objects.get(kind=CashKind.REFUND).amount == -2_000
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (0, 1_000)
    # لا رد نفس الكمية مرتين: بقي 2 فقط
    with pytest.raises(InvalidDocument) as exc:
        _return(base, sale, 3_000, "r3", shift=shift, cash_refund=4_500)
    assert exc.value.extra["available"] == 2_000
    # بلا عميل: رد نقدي فقط، لا رصيد ولا تخفيض دين
    anon = _sale(base, shift, 1_000, [{"method": "cash", "amount": 1_500}], "s2")
    with pytest.raises(InvalidDocument, match="عميلاً"):
        _return(base, anon, 1_000, "r4", shift=shift, customer_credit=1_500)
    _return(base, anon, 1_000, "r5", shift=shift, cash_refund=1_500)
    assert not UserPermission.objects.exists()
    with pytest.raises(PermissionDeniedError):
        _return(
            base, sale, 1_000, "r6", actor=base["users"]["cashier"], shift=shift, cash_refund=1_500
        )
    assert manager.is_active
    _ok()


def test_no_cash_out_for_unpaid_goods(base):
    """فاتورة آجلة غير مسددة: لا رد نقدي ولا رصيد؛ تخفيض الدين فقط حتى المتبقي."""
    cust = base["customer"]
    shift = _seed(base)
    sale = _sale(
        base,
        shift,
        4_000,
        [{"method": "cash", "amount": 1_000}, {"method": "credit", "amount": 5_000}],
        "s1",
        customer=cust,
    )
    with pytest.raises(InvalidDocument, match="لم تُسدَّد"):
        _return(base, sale, 2_000, "r1", shift=shift, cash_refund=3_000)
    # المسدَّد 1,000 فقط: رد نقدي 1,000 + تخفيض دين 2,000 مقبول
    _return(base, sale, 2_000, "r2", shift=shift, reduce_debt=2_000, cash_refund=1_000)
    assert compute_position(cust.id).receivable == 3_000
    # بعد تحصيل 2,500 يبقى 500 غير مسدَّد: تخفيض 1,500 يتجاوزه
    P.post_receipt(
        base["users"]["cashier"], cust.id, 2_500, "cash", "r9", shift_id=shift.id, now=NOW
    )
    with pytest.raises(InvalidDocument, match="يتجاوز المتبقي"):
        _return(base, sale, 1_000, "r3", reduce_debt=1_500)
    _ok()


def test_return_with_pending_bank_keeps_pending_separate(base):
    cust = base["customer"]
    shift = _seed(base)
    sale = _sale(
        base,
        shift,
        2_000,
        [{"method": "bank", "amount": 3_000, "reference": "BK"}],
        "s1",
        customer=cust,
    )
    assert compute_position(cust.id).pending_bank == 3_000
    _return(base, sale, 1_000, "r1", reduce_debt=1_500)
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.pending_bank) == (1_500, 3_000)
    payment = SalePayment.objects.get()
    P.confirm_bank_transfer(base["users"]["owner"], payment.id, "confirmed", "c1", now=NOW)
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit, pos.pending_bank) == (0, 1_500, 0)  # الزائد رصيد مقدم
    _ok()


# ---------- الرصيد المقدم ----------


def test_credit_applied_automatically_and_manually_and_reversed(base):
    cust, cashier = base["customer"], base["users"]["cashier"]
    shift = _seed(base)
    _sale(base, shift, 2_000, [{"method": "credit", "amount": 3_000}], "s1", customer=cust)
    P.post_receipt(cashier, cust.id, 5_000, "cash", "r1", shift_id=shift.id, now=NOW)  # زائد 2,000
    assert compute_position(cust.id).credit == 2_000
    # فاتورة جديدة بـuse_credit: الرصيد يسدّدها ويُخصم من فحص السقف
    sale2 = _sale(
        base,
        shift,
        1_000,
        [{"method": "credit", "amount": 1_500}],
        "s2",
        customer=cust,
        use_credit=True,
    )
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (0, 500)
    applied = CustomerReceipt.objects.get(kind="credit_applied")
    assert applied.amount == 1_500 and applied.source_id == sale2.id
    # يدوياً: دين جديد 1,500 والرصيد 500 → يطبّق 500
    _sale(base, shift, 1_000, [{"method": "credit", "amount": 1_500}], "s3", customer=cust)
    res = P.apply_customer_credit(cashier, cust.id, "ap1", now=NOW)
    assert res.result["applied"] == 500
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (1_000, 0)
    with pytest.raises(InvalidDocument):
        P.apply_customer_credit(cashier, cust.id, "ap2")
    # عكس سند التطبيق يعيد الرصيد والدين
    P.reverse_receipt(base["users"]["manager"], res.document_id, "خطأ", "rv1", now=NOW)
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (1_500, 500)
    _ok()


# ---------- الإعفاء ----------


def test_waive_debt_owner_only_with_reason(base):
    cust, owner, manager = base["customer"], base["users"]["owner"], base["users"]["manager"]
    shift = _seed(base)
    _sale(base, shift, 2_000, [{"method": "credit", "amount": 3_000}], "s1", customer=cust)
    with pytest.raises(PermissionDeniedError):
        P.waive_debt(manager, cust.id, 500, "قديم", "w0")
    with pytest.raises(InvalidDocument):
        P.waive_debt(owner, cust.id, 500, "  ", "w1")
    res = P.waive_debt(owner, cust.id, 500, "عميل قديم متوفى", "w2", now=NOW)
    assert compute_position(cust.id).receivable == 2_500
    assert CustomerReceipt.objects.get(pk=res.document_id).kind == "write_off"
    assert CashMovement.objects.filter(kind=CashKind.COLLECTION_CASH).count() == 0  # ليس تحصيلاً
    with pytest.raises(InvalidDocument, match="أكبر من الدين"):
        P.waive_debt(owner, cust.id, 10_000, "x", "w3")
    P.reverse_receipt(owner, res.document_id, "تراجع", "w4", now=NOW)
    assert compute_position(cust.id).receivable == 3_000
    _ok()


# ---------- الأرصدة الافتتاحية ----------


def test_opening_balances_no_sales_no_stock_and_aging(base):
    owner = base["users"]["owner"]
    cust = base["customer"]
    sup = Supplier.objects.create(name="مورد قديم")
    with pytest.raises(PermissionDeniedError):
        P.post_opening_balance(
            base["users"]["manager"],
            "ob0",
            customer_id=cust.id,
            amount=100,
            as_of=dt.date(2026, 9, 1),
        )
    res = P.post_opening_balance(
        owner, "ob1", customer_id=cust.id, amount=7_000, as_of=dt.date(2026, 9, 1), now=NOW
    )
    P.post_opening_balance(
        owner, "ob2", supplier_id=sup.id, amount=4_000, as_of=dt.date(2026, 10, 1), now=NOW
    )
    assert P.post_opening_balance(
        owner, "ob1", customer_id=cust.id, amount=7_000, as_of=dt.date(2026, 9, 1)
    ).replayed
    with pytest.raises(InvalidDocument):
        P.post_opening_balance(
            owner,
            "ob3",
            customer_id=cust.id,
            supplier_id=sup.id,
            amount=1,
            as_of=dt.date(2026, 9, 1),
        )
    assert OpeningBalance.objects.count() == 2 and res.result["number"] == "OPN-000001"
    assert Sale.objects.count() == 0 and StockMovement.objects.count() == 0
    cust.refresh_from_db()
    sup.refresh_from_db()
    assert cust.receivable_balance == 7_000 and sup.payable_balance == 4_000
    entry = ReceivableEntry.objects.get(kind="opening_balance")
    assert entry.due_date == dt.date(2026, 9, 1)  # الأعمار من تاريخ البدء
    report = aging.customer_aging(as_of=dt.date(2026, 11, 3))
    assert report["customers"][cust.id]["d61_90"] == 7_000  # 63 يوماً
    assert report["totals"]["total"] == 7_000
    _ok()


def test_aging_buckets():
    as_of = dt.date(2026, 11, 3)
    assert aging.bucket_for(dt.date(2026, 11, 10), as_of) == "not_due"
    assert aging.bucket_for(dt.date(2026, 11, 3), as_of) == "not_due"
    assert aging.bucket_for(dt.date(2026, 10, 20), as_of) == "d1_30"
    assert aging.bucket_for(dt.date(2026, 9, 10), as_of) == "d31_60"
    assert aging.bucket_for(dt.date(2026, 8, 10), as_of) == "d61_90"
    assert aging.bucket_for(dt.date(2026, 1, 1), as_of) == "d90_plus"


# ---------- القسم 11: سند على عميل خاطئ، عميلان بنفس الهاتف، وردية فيها تحصيل قديم ----------


def test_wrong_customer_receipt_reverse_then_new(base):
    cashier, manager = base["users"]["cashier"], base["users"]["manager"]
    shift = _seed(base)
    right = base["customer"]
    wrong = Customer.objects.create(
        name="عثمان", phone=right.phone, credit_allowed=True, credit_limit=10_000
    )
    assert Customer.objects.filter(phone=right.phone).count() == 2  # لا دمج
    _sale(base, shift, 2_000, [{"method": "credit", "amount": 3_000}], "s1", customer=right)
    bad = P.post_receipt(cashier, wrong.id, 2_000, "cash", "r1", shift_id=shift.id, now=NOW)
    assert compute_position(wrong.id).credit == 2_000  # لا دين على عثمان: كله رصيد مقدم
    P.reverse_receipt(
        manager, bad.document_id, "سند على عميل خاطئ", "rv", shift_id=shift.id, now=NOW
    )
    P.post_receipt(cashier, right.id, 2_000, "cash", "r2", shift_id=shift.id, now=NOW)
    assert compute_position(wrong.id).credit == 0 and compute_position(right.id).receivable == 1_000
    assert (
        CustomerReceipt.objects.filter(customer=wrong).count() == 2
    )  # الأصل والعكس باقيان؛ لا محو
    # الوردية: تحصيل قديم 2,000 (صافي) ليس مبيعات
    summary = P.close_shift(cashier, shift.id, 5_000 + 2_000, "c", now=NOW).result
    # التحصيل إجمالي بنوعه (4,000) والرد النقدي للسند المعكوس بند منفصل (−2,000)؛ الصافي 2,000
    assert summary["sales_total"] == 3_000 and summary["collections_cash"] == 4_000
    assert summary["expected_cash"] == 7_000 and summary["refunds"] == -2_000
    _ok()


def test_rebuild_detects_credit_tampering(base):
    cust, cashier = base["customer"], base["users"]["cashier"]
    shift = _seed(base)
    P.post_receipt(cashier, cust.id, 1_000, "cash", "r1", shift_id=shift.id, now=NOW)
    CustomerCredit.objects.update(remaining=999)
    assert not rebuild(apply=False)["ok"]
    rebuild(apply=True)
    assert CustomerCredit.objects.get().remaining == 1_000 and rebuild(apply=False)["ok"]


def test_sales_return_recorded_with_historical_price(base):
    cust = base["customer"]
    shift = _seed(base)
    sale = _sale(base, shift, 2_000, [{"method": "credit", "amount": 3_000}], "s1", customer=cust)
    base["sugar"].sale_price = 9_999  # تغيير السعر بعد البيع لا يغيّر قيمة المرتجع
    base["sugar"].save()
    res = _return(base, sale, 1_000, "r1", reduce_debt=1_500)
    ret = SalesReturn.objects.get(pk=res.document_id)
    assert ret.lines.get().amount == 1_500 and ret.total == 1_500
    assert P.post_sales_return(
        base["users"]["manager"],
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=[P.ReturnLineInput(sale_line_id=str(sale.lines.get().id), qty_milli=1_000)],
            reason="مرتجع اختبار",
            reduce_debt=1_500,
        ),
        "r1",
    ).replayed


def test_credit_note_does_not_count_as_payment_for_later_refund(base):
    """مرتجع بإشعار دائن يخفّض القيد؛ مرتجع لاحق لا يجد في ذلك «مدفوعاً» يرده نقداً."""
    cust = base["customer"]
    shift = _seed(base)
    sale = _sale(base, shift, 4_000, [{"method": "credit", "amount": 6_000}], "s1", customer=cust)
    _return(base, sale, 2_000, "r1", reduce_debt=3_000)
    assert compute_position(cust.id).receivable == 3_000
    with pytest.raises(InvalidDocument, match="لم تُسدَّد"):
        _return(base, sale, 1_000, "r2", shift=shift, cash_refund=1_500)
    # بعد تحصيل 1,500 نقداً يجوز رد 1,500 نقداً فقط
    P.post_receipt(
        base["users"]["cashier"], cust.id, 1_500, "cash", "rc", shift_id=shift.id, now=NOW
    )
    _return(base, sale, 1_000, "r3", shift=shift, cash_refund=1_500)
    with pytest.raises(InvalidDocument, match="لم تُسدَّد"):
        _return(base, sale, 1_000, "r4", shift=shift, cash_refund=1_500)
    _ok()
