"""مرجع بنكك المكرر: تنبيه قبل الحفظ وقبل التأكيد، لا منع.

إشعار واحد قد يسدد فاتورتين فعلاً، لذلك يُسمح بالمتابعة بعد تأكيد صريح يُسجَّل في سجل العمليات.
الدفعة المرفوضة والمستند المعكوس لا يُحسبان استعمالاً للمرجع.
"""

from rest_framework.response import Response

from backend.core.models import DocumentStatus, IdempotencyRecord
from backend.core.textnorm import normalize_reference, normalized_reference
from backend.ledger.models import CustomerReceipt, ReceiptKind, ReceiptMethod
from backend.sales.models import BankStatus, PaymentMethod, SalePayment

from .audit import record

CONFIRM_FIELD = "confirm_duplicate_reference"


def previous_uses(reference: str, *, exclude_payment=None) -> list[dict]:
    ref = normalize_reference(reference or "")
    if not ref:
        return []
    payments = (
        SalePayment.objects.select_related("sale", "sale__customer")
        .alias(ref=normalized_reference("reference"))
        .filter(
            ref__iexact=ref,
            method=PaymentMethod.BANK,
            sale__status=DocumentStatus.POSTED,
            sale__reversal_of__isnull=True,
        )
        .exclude(bank_status=BankStatus.REJECTED)
    )
    if exclude_payment is not None:
        payments = payments.exclude(pk=exclude_payment)
    receipts = (
        CustomerReceipt.objects.select_related("customer")
        .alias(ref=normalized_reference("reference"))
        # سند تأكيد التحويل يكرر مرجع دفعته نفسها؛ المستقل هو سند التحصيل
        .filter(
            ref__iexact=ref,
            method=ReceiptMethod.BANK,
            kind=ReceiptKind.COLLECTION,
            status=DocumentStatus.POSTED,
            reversal_of__isnull=True,
        )
    )
    uses = [
        {
            "number": p.sale.number,
            "customer": p.sale.customer.name if p.sale.customer_id else "",
            "amount": p.amount,
            "at": p.sale.posted_at.isoformat(),
        }
        for p in payments
    ] + [
        {
            "number": r.number,
            "customer": r.customer.name,
            "amount": r.amount,
            "at": r.posted_at.isoformat(),
        }
        for r in receipts
    ]
    return sorted(uses, key=lambda u: u["at"])


def duplicate_response(uses: list[dict]) -> Response:
    return Response(
        {
            "error": "duplicate_reference",
            "detail": "مرجع التحويل هذا مسجَّل من قبل. تأكد أنه ليس الإشعار نفسه.",
            "uses": uses,
        },
        status=409,
    )


def already_done(key: str) -> bool:
    """إعادة طلب نُفِّذ: تُعاد نتيجته الأصلية، ولا يُعدّ مستنده تكراراً لنفسه."""
    return IdempotencyRecord.objects.filter(key=key).exists()


def record_override(actor, target_type: str, target_id, number, reference, uses) -> None:
    record(
        actor,
        "bank.duplicate_reference",
        target_type,
        target_id,
        {
            "number": number,
            "reference": reference,
            "used_in": ", ".join(u["number"] for u in uses),
        },
    )
