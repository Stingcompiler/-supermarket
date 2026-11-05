"""إعادة مراجعة بوابة المرحلة 4 (Fable 5.1، 2026-11-05). كُتبت لتفشل قبل الإصلاح (خطة المراجعة 6).

4-S1 إعفاء بتخصيص يدوي على قيد فاتورة معكوسة يُنشئ ديناً سالباً لا يلتقطه rebuild؛
4-S2 بعد عكس سند التحصيل (أو سند الرصيد الذي أنشأته الفاتورة) يبقى عكس الفاتورة مرفوضاً
برسالة «اعكس السند أولاً» إلى الأبد.
"""

import pytest

from backend.core.management.commands.rebuild_balances import rebuild
from backend.ledger.aging import customer_aging
from backend.ledger.models import CustomerReceipt, ReceivableEntry
from backend.ledger.position import compute_position
from backend.services import posting as P
from backend.services.exceptions import CreditLimitExceeded, InvalidDocument
from tests.test_review_gate3_fixes import NOW, _shift

pytestmark = pytest.mark.django_db


def _consistent(customer):
    """لا دين سالب، Σ الأعمار = الدين، المخزّن = المحسوب، rebuild راضٍ."""
    customer.refresh_from_db()
    pos = compute_position(customer.id)
    assert pos.receivable >= 0 and pos.credit >= 0, (pos.receivable, pos.credit)
    assert customer.receivable_balance == pos.receivable
    assert customer.credit_balance == pos.credit
    assert customer_aging(customer_id=customer.id)["totals"]["total"] == pos.receivable
    report = rebuild(apply=False)
    assert report["ok"], report
    return pos


def _credit_sale(base, shift, qty, amount, key):
    return P.post_sale(
        base["users"]["owner"],
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=qty)],
            payments=[P.PaymentInput(method="credit", amount=amount)],
            customer_id=str(base["customer"].id),
        ),
        key,
        now=NOW,
    )


# ---------- 4-S1: إعفاء على قيد معكوس ----------


def test_waiver_cannot_be_allocated_to_a_reversed_entry(base):
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    sale = _credit_sale(base, shift, 2_000, 3_000, "sale")
    entry = ReceivableEntry.objects.get(source_type="sale", source_id=sale.document_id)
    P.reverse_sale(owner, sale.document_id, "غلط", "rev", shift_id=str(shift.id), now=NOW)
    assert _consistent(customer).receivable == 0
    with pytest.raises(InvalidDocument, match="معكوس"):
        P.waive_debt(
            owner, customer.id, 3_000, "تسوية", "w1", manual_allocations=[(entry.id, 3_000)]
        )
    assert not CustomerReceipt.objects.filter(kind="write_off").exists()
    assert _consistent(customer).receivable == 0
    # سقف الدين يبقى فاعلاً: لا دين سالب يخفي فاتورة آجلة فوق السقف
    customer.credit_limit = 1_000
    customer.save(update_fields=["credit_limit"])
    with pytest.raises(CreditLimitExceeded):
        _credit_sale(base, shift, 2_000, 3_000, "sale-over-limit")
    customer.credit_limit = 10_000
    customer.save(update_fields=["credit_limit"])
    # قيد معكوس بين قيود حية: الإعفاء التلقائي (FIFO) يتجاوزه ويطفئ الحي فقط
    live = _credit_sale(base, shift, 1_000, 1_500, "sale-live")
    P.waive_debt(owner, customer.id, 1_500, "تسوية", "w2")
    assert _consistent(customer).receivable == 0
    live_entry = ReceivableEntry.objects.get(source_type="sale", source_id=live.document_id)
    assert live_entry.remaining == 0
    entry.refresh_from_db()
    assert entry.remaining == entry.amount  # المعكوس لم يُمس


# ---------- 4-S2: عكس الفاتورة بعد عكس سندها ----------


def test_reverse_sale_allowed_after_its_collection_receipt_was_reversed(base):
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    sale = _credit_sale(base, shift, 2_000, 3_000, "sale")
    rc = P.post_receipt(owner, customer.id, 1_000, "cash", "rc", shift_id=str(shift.id), now=NOW)
    assert _consistent(customer).receivable == 2_000
    with pytest.raises(InvalidDocument, match="اعكس السند أولاً"):
        P.reverse_sale(owner, sale.document_id, "غلط", "rev0", shift_id=str(shift.id), now=NOW)
    P.reverse_receipt(owner, rc.document_id, "خطأ", "rr", shift_id=str(shift.id), now=NOW)
    assert _consistent(customer).receivable == 3_000
    P.reverse_sale(owner, sale.document_id, "غلط", "rev", shift_id=str(shift.id), now=NOW)
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit) == (0, 0)
    assert sum(e.remaining for e in ReceivableEntry.objects.filter(customer=customer)) == 0


def test_reverse_sale_allowed_after_its_credit_receipt_was_reversed_by_hand(base):
    owner, customer, sugar = base["users"]["owner"], base["customer"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    P.post_receipt(owner, customer.id, 5_000, "cash", "rc", shift_id=str(shift.id), now=NOW)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=2_000)],
            payments=[P.PaymentInput(method="credit", amount=3_000)],
            customer_id=str(customer.id),
            use_credit=True,
        ),
        "sale",
        now=NOW,
    )
    assert sale.result["credit_used"] == 3_000
    applied = CustomerReceipt.objects.get(kind="credit_applied", reversal_of__isnull=True)
    # المستخدم عكس سند الرصيد يدوياً قبل أن يعكس الفاتورة
    P.reverse_receipt(owner, applied.id, "خطأ", "rr", now=NOW)
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit) == (3_000, 5_000)
    P.reverse_sale(owner, sale.document_id, "غلط", "rev", shift_id=str(shift.id), now=NOW)
    pos = _consistent(customer)
    assert (pos.receivable, pos.credit) == (0, 5_000)
    # سند حي من مصدر آخر ما زال يمنع العكس
    sale2 = _credit_sale(base, shift, 1_000, 1_500, "sale2")
    P.post_receipt(owner, customer.id, 500, "cash", "rc2", shift_id=str(shift.id), now=NOW)
    with pytest.raises(InvalidDocument, match="اعكس السند أولاً"):
        P.reverse_sale(owner, sale2.document_id, "غلط", "rev2", shift_id=str(shift.id), now=NOW)
    _consistent(customer)
