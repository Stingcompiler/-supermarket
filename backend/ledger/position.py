"""موقف العميل المشتق من الدفتر: الدين، المقدم، المعلّق، وكشف الحركات."""

from dataclasses import dataclass

from django.db.models import Sum

from backend.sales.models import BankStatus, PaymentMethod, SalePayment

from .models import (
    CustomerCredit,
    CustomerReceipt,
    ReceiptAllocation,
    ReceiptKind,
    ReceivableEntry,
)


@dataclass(frozen=True)
class Position:
    receivable: int  # الدين المستحق (مجموع المتبقي من القيود)
    credit: int  # رصيد مقدم للعميل
    pending_bank: int  # تحويلات معلّقة لم تُطفئ الدين بعد

    @property
    def net(self) -> int:
        return self.receivable - self.credit


def compute_position(customer_id) -> Position:
    # مجموع موقَّع: القيود العكسية سالبة وتبقى كذلك فتُصفّي أصلها
    receivable = (
        ReceivableEntry.objects.filter(customer_id=customer_id).aggregate(s=Sum("remaining"))["s"]
        or 0
    )
    credit = (
        CustomerCredit.objects.filter(customer_id=customer_id, remaining__gt=0).aggregate(
            s=Sum("remaining")
        )["s"]
        or 0
    )
    pending = (
        SalePayment.objects.filter(
            sale__customer_id=customer_id,
            sale__status="posted",
            method=PaymentMethod.BANK,
            bank_status=BankStatus.PENDING,
        ).aggregate(s=Sum("amount"))["s"]
        or 0
    )
    return Position(receivable=receivable, credit=credit, pending_bank=pending)


def rebuild_receivable_from_allocations(customer_id) -> tuple[int, int]:
    """إعادة حساب `remaining` لكل قيد من مجموع تخصيصاته؛ يعيد (الدين الناتج، عدد الصفوف المصحَّحة)."""
    total = 0
    fixed = 0
    for entry in ReceivableEntry.objects.filter(customer_id=customer_id):
        if entry.amount <= 0:
            expected = entry.amount  # القيد العكسي ثابت بقيمته السالبة
        else:
            allocated = (
                ReceiptAllocation.objects.filter(entry=entry).aggregate(s=Sum("amount"))["s"] or 0
            )
            expected = entry.amount - allocated
        if entry.remaining != expected:
            entry.remaining = expected
            entry.save(update_fields=["remaining"])
            fixed += 1
        total += expected
    return total, fixed


def statement(customer_id) -> list[dict]:
    """حركات العميل مرتبة بالتسلسل العام: قيود وسندات (لا يُعاد حساب شيء هنا)."""
    rows = []
    for e in ReceivableEntry.objects.filter(customer_id=customer_id):
        rows.append(
            {
                "sequence": e.sequence,
                "type": "entry",
                "kind": e.kind,
                "amount": e.amount,
                "ref": str(e.source_id),
                "at": e.created_at,
            }
        )
    for r in CustomerReceipt.objects.filter(customer_id=customer_id):
        # تطبيق رصيد مقدم (وعكسه) يحوّل بين «رصيد مقدم» و«دين» ولا يُدخل مالاً جديداً:
        # يُعرض في الكشف لكنه لا يغيّر الرصيد الجاري (الذي أُنقص أصلاً عند قبض الزائد).
        transfer = r.kind == ReceiptKind.CREDIT_APPLIED
        rows.append(
            {
                "sequence": r.sequence,
                "type": "receipt",
                "kind": r.kind,
                "method": r.method,
                "amount": -r.amount,
                "ref": r.number,
                "at": r.posted_at,
                "status": r.status,
                "affects_balance": not transfer,
            }
        )
    rows.sort(key=lambda x: x["sequence"])
    running = 0
    for row in rows:
        if row.get("affects_balance", True):
            running += row["amount"]
        row["balance_after"] = running
    return rows
