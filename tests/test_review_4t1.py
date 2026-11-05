"""4-T1 (إعادة مراجعة بوابة 4 الثانية). كُتب ليفشل قبل الإصلاح (خطة المراجعة، القسم 6).

فيض سند تأكيد تحويل بنكك لا يُخصَّص على فواتير أخرى (كان FIFO) بل يصير رصيداً مقدماً؛ وإلا صارت
الفاتورة الأخرى غير قابلة للعكس أبداً لأن سند التأكيد لا يُعكس يدوياً ومستنده فاتورة مؤكدة.
"""

import pytest

from backend.ledger.models import CustomerCredit, CustomerReceipt, ReceivableEntry
from backend.sales.models import Sale, SalePayment
from backend.services import posting as P
from tests.test_review_gate3_fixes import NOW, _shift
from tests.test_review_gate4_rereview import _consistent, _credit_sale

pytestmark = pytest.mark.django_db


def _bank_sale(base, shift, qty, amount, key):
    res = P.post_sale(
        base["users"]["owner"],
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=qty)],
            payments=[P.PaymentInput(method="bank", amount=amount, reference="TX")],
            customer_id=str(base["customer"].id),
        ),
        key,
        now=NOW,
    )
    return Sale.objects.get(pk=res.document_id)


def test_bank_confirmation_overflow_becomes_credit_not_an_allocation_on_other_invoices(base):
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    a = _credit_sale(base, shift, 2_000, 3_000, "a")  # آجلة 3,000
    b = _bank_sale(base, shift, 2_000, 3_000, "b")  # بنكك معلّق 3,000
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit, pos.pending_bank) == (6_000, 0, 3_000)
    # سند نقدي يدوي 2,000 على فاتورة B قبل تأكيد تحويلها
    entry_b = ReceivableEntry.objects.get(source_type="sale", source_id=b.id)
    P.post_receipt(
        owner,
        customer.id,
        2_000,
        "cash",
        "rc",
        shift_id=str(shift.id),
        manual_allocations=[(entry_b.id, 2_000)],
        now=NOW,
    )
    assert _consistent(customer).receivable == 4_000
    payment = SalePayment.objects.get(sale=b)
    P.confirm_bank_transfer(owner, payment.id, "confirmed", "cb", now=NOW)
    pos = _consistent(customer)
    # 1,000 يطفئ بقية B، والفيض 2,000 رصيد مقدم لا تخصيص على A
    assert (pos.receivable, pos.credit, pos.pending_bank) == (3_000, 2_000, 0)
    entry_a = ReceivableEntry.objects.get(source_type="sale", source_id=a.document_id)
    assert entry_a.remaining == 3_000 and not entry_a.allocations.exists()
    confirmation = CustomerReceipt.objects.get(kind="bank_confirmation")
    assert CustomerCredit.objects.get(receipt=confirmation).remaining == 2_000
    # A ما زالت قابلة للعكس (كانت مسدودة بـ«اعكس السند أولاً» إلى الأبد)
    P.reverse_sale(owner, a.document_id, "غلط", "rev-a", shift_id=str(shift.id), now=NOW)
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit) == (0, 2_000)
    # الرصيد المقدم من الفيض يُستهلك مرة واحدة في فاتورة تالية
    nxt = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=1_000)],
            payments=[P.PaymentInput(method="credit", amount=1_500)],
            customer_id=str(customer.id),
            use_credit=True,
        ),
        "next",
        now=NOW,
    )
    assert nxt.result["credit_used"] == 1_500
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit) == (0, 500)


def test_bank_confirmation_still_settles_its_own_invoice_first(base):
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    _credit_sale(base, shift, 2_000, 3_000, "a")
    b = _bank_sale(base, shift, 2_000, 3_000, "b")
    P.confirm_bank_transfer(owner, SalePayment.objects.get(sale=b).id, "confirmed", "cb", now=NOW)
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit, pos.pending_bank) == (3_000, 0, 0)
    assert ReceivableEntry.objects.get(source_type="sale", source_id=b.id).remaining == 0
