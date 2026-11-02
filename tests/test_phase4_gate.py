"""بوابة المرحلة 4 (الأهم): دفتر حركات العميل يطابق رصيده بعد كل خطوة في كل سيناريو؛
التحصيل القديم لا يظهر مبيعات؛ المعلّق لا يخفض الدين المؤكد ولا يدخل النقد المتوقع.
"""

import datetime as dt

import pytest
from django.utils import timezone

from backend.cash.models import Shift
from backend.core.management.commands.rebuild_balances import rebuild
from backend.ledger.position import compute_position, statement
from backend.sales.models import Sale, SalePayment
from backend.services import posting as P

pytestmark = pytest.mark.django_db
NOW = timezone.make_aware(dt.datetime(2026, 11, 3, 10, 0))


def _check(customer):
    """الكشف يطابق الموقف: آخر رصيد جارٍ = الدين − الرصيد المقدم، وإعادة البناء مطابقة."""
    pos = compute_position(customer.id)
    rows = statement(customer.id)
    running = rows[-1]["balance_after"] if rows else 0
    assert running == pos.net, {"statement": running, "position": pos}
    assert rebuild(apply=False)["ok"]


def _sale(base, shift, qty, payments, key, customer, use_credit=False):
    data = P.SaleInput(
        shift_id=str(shift.id),
        lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=qty)],
        payments=[P.PaymentInput(**p) for p in payments],
        customer_id=str(customer.id),
        use_credit=use_credit,
    )
    return Sale.objects.get(
        pk=P.post_sale(base["users"]["cashier"], data, key, now=NOW).document_id
    )


def test_statement_matches_position_through_every_scenario(base):
    owner, cashier, manager = (
        base["users"]["owner"],
        base["users"]["cashier"],
        base["users"]["manager"],
    )
    cust = base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 50_000, 1_000_000, "op")
    shift = Shift.objects.get(pk=P.open_shift(cashier, 5_000, "shf").document_id)
    _check(cust)
    P.post_opening_balance(
        owner, "ob", customer_id=cust.id, amount=2_000, as_of=dt.date(2026, 8, 1), now=NOW
    )
    _check(cust)
    sale = _sale(
        base,
        shift,
        6_000,
        [{"method": "cash", "amount": 4_000}, {"method": "credit", "amount": 5_000}],
        "s1",
        cust,
    )
    _check(cust)
    P.post_receipt(cashier, cust.id, 3_000, "cash", "r1", shift_id=shift.id, now=NOW)
    _check(cust)
    line = sale.lines.get()
    P.post_sales_return(
        manager,
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=[P.ReturnLineInput(str(line.id), 1_000)],
            reason="تالف",
            reduce_debt=1_500,
        ),
        "ret1",
        now=NOW,
    )
    _check(cust)
    P.post_receipt(
        cashier, cust.id, 6_000, "cash", "r2", shift_id=shift.id, now=NOW
    )  # زائد → رصيد مقدم
    _check(cust)
    assert compute_position(cust.id).credit > 0
    _sale(
        base, shift, 1_000, [{"method": "credit", "amount": 1_500}], "s2", cust, use_credit=True
    )  # يستهلك الرصيد
    _check(cust)
    P.post_receipt(
        cashier, cust.id, 4_000, "cash", "r3", shift_id=shift.id, now=NOW
    )  # رصيد مقدم جديد
    _sale(base, shift, 1_000, [{"method": "credit", "amount": 1_500}], "s3", cust)
    applied = P.apply_customer_credit(cashier, cust.id, "ap", now=NOW)
    _check(cust)
    P.reverse_receipt(manager, applied.document_id, "خطأ", "rv-ap", now=NOW)
    _check(cust)
    P.waive_debt(owner, cust.id, 500, "تسوية", "w1", now=NOW)
    _check(cust)
    bank_sale = _sale(
        base, shift, 2_000, [{"method": "bank", "amount": 3_000, "reference": "BK"}], "s4", cust
    )
    _check(cust)
    pending = SalePayment.objects.get(sale=bank_sale)
    pos_before = compute_position(cust.id)
    assert pos_before.pending_bank == 3_000  # المعلّق ليس ديناً مطفأً
    P.confirm_bank_transfer(manager, pending.id, "confirmed", "cf", now=NOW)
    _check(cust)
    assert compute_position(cust.id).pending_bank == 0
    # التحصيل القديم ليس مبيعات، والمعلّق لم يدخل النقد المتوقع
    summary = P.close_shift(
        cashier, shift.id, 5_000 + 4_000 + 3_000 + 6_000 + 4_000, "c", now=NOW
    ).result
    assert summary["sales_total"] == 9_000 + 1_500 + 1_500 + 3_000
    assert summary["collections_cash"] == 3_000 + 6_000 + 4_000
    assert (
        summary["expected_cash"] == 5_000 + 4_000 + 13_000
    )  # بلا البنكك (3,000 مؤكد لاحقاً، خارج الدرج)
    assert summary["bank_confirmed"] == 3_000 and summary["bank_pending"] == 0
