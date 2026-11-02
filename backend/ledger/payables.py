"""دفتر الموردين: قيود مستحقة وتخصيص الدفعات (الأقدم استحقاقاً أولاً). داخل معاملة الاعتماد فقط."""

from django.db.models import Sum

from backend.core import runtime

from .models import PayableAllocation, PayableEntry


def outstanding(supplier_id) -> int:
    """المستحق للمورد = مجموع `remaining` الموقَّع (المرتجعات سالبة ثابتة)."""
    return (
        PayableEntry.objects.filter(supplier_id=supplier_id).aggregate(s=Sum("remaining"))["s"] or 0
    )


def add_entry(
    supplier, kind: str, amount: int, due_date, source_type: str, source_id, sequence: int
):
    return PayableEntry.objects.create(
        supplier=supplier,
        sequence=sequence,
        run_id=runtime.RUN_ID,
        kind=kind,
        amount=amount,
        remaining=amount,
        due_date=due_date,
        source_type=source_type,
        source_id=source_id,
    )


def allocate_fifo(supplier_id, payment_id, amount: int, next_sequence) -> int:
    """يخصص الدفعة على القيود الموجبة المفتوحة بالأقدم استحقاقاً؛ يعيد المخصَّص فعلاً."""
    remaining = amount
    entries = PayableEntry.objects.filter(supplier_id=supplier_id, remaining__gt=0).order_by(
        "due_date", "sequence"
    )
    for entry in entries:
        if remaining <= 0:
            break
        take = min(entry.remaining, remaining)
        entry.remaining -= take
        entry.save(update_fields=["remaining"])
        PayableAllocation.objects.create(
            payment_id=payment_id, entry=entry, amount=take, sequence=next_sequence()
        )
        remaining -= take
    return amount - remaining


def rebuild_remaining(supplier_id) -> tuple[int, int]:
    """remaining = amount − Σتخصيصات للقيود الموجبة؛ السالبة ثابتة.

    يعيد (المستحق، عدد الصفوف المصحَّحة).
    """
    total = 0
    fixed = 0
    for entry in PayableEntry.objects.filter(supplier_id=supplier_id):
        if entry.amount <= 0:
            expected = entry.amount
        else:
            allocated = (
                PayableAllocation.objects.filter(entry=entry).aggregate(s=Sum("amount"))["s"] or 0
            )
            expected = entry.amount - allocated
        if entry.remaining != expected:
            entry.remaining = expected
            entry.save(update_fields=["remaining"])
            fixed += 1
        total += expected
    return total, fixed
