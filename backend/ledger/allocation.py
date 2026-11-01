"""تخصيص السندات على القيود: الأقدم استحقاقاً أولاً، ولا تخصيص فوق المتاح.

يُستدعى من داخل معاملة أمر الاعتماد فقط (لا يفتح معاملة بنفسه).
"""

from collections.abc import Iterable

from .models import CustomerReceipt, ReceiptAllocation, ReceivableEntry


class AllocationError(ValueError):
    pass


def open_entries(customer_id) -> list[ReceivableEntry]:
    return list(
        ReceivableEntry.objects.filter(
            customer_id=customer_id, remaining__gt=0, reversed_by__isnull=True
        ).order_by("due_date", "sequence")
    )


def allocate_fifo(
    receipt: CustomerReceipt,
    amount: int,
    next_sequence,
    entries: Iterable[ReceivableEntry] | None = None,
) -> tuple[list[ReceiptAllocation], int]:
    """يخصص `amount` على القيود المفتوحة بالترتيب؛ يعيد (التخصيصات، الزائد غير المخصَّص)."""
    if amount < 0:
        raise AllocationError("مبلغ التخصيص لا يكون سالباً")
    remaining = amount
    created: list[ReceiptAllocation] = []
    for entry in entries if entries is not None else open_entries(receipt.customer_id):
        if remaining == 0:
            break
        take = min(entry.remaining, remaining)
        if take <= 0:
            continue
        entry.remaining -= take
        entry.save(update_fields=["remaining"])
        created.append(
            ReceiptAllocation.objects.create(
                receipt=receipt, entry=entry, amount=take, sequence=next_sequence()
            )
        )
        remaining -= take
    return created, remaining


def allocate_to_entry(
    receipt: CustomerReceipt, entry: ReceivableEntry, amount: int, next_sequence
) -> ReceiptAllocation:
    """تخصيص محدد على قيد بعينه (دفع مع الفاتورة)؛ لا يتجاوز المتبقي."""
    if amount <= 0:
        raise AllocationError("مبلغ التخصيص يجب أن يكون موجباً")
    if amount > entry.remaining:
        raise AllocationError("التخصيص يتجاوز المتبقي من القيد")
    entry.remaining -= amount
    entry.save(update_fields=["remaining"])
    return ReceiptAllocation.objects.create(
        receipt=receipt, entry=entry, amount=amount, sequence=next_sequence()
    )
