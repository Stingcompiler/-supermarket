"""الرصيد المقدم للعميل: استهلاكه في سداد ديونه وإعادة بنائه. داخل معاملة الاعتماد فقط."""

from django.db.models import Sum

from .models import CustomerCredit, CustomerCreditUse


def available(customer_id) -> int:
    return (
        CustomerCredit.objects.filter(customer_id=customer_id, remaining__gt=0).aggregate(
            s=Sum("remaining")
        )["s"]
        or 0
    )


def consume(customer_id, receipt, amount: int, next_sequence) -> int:
    """يستهلك حتى `amount` من الأرصدة المقدمة بالأقدم أولاً؛ يعيد المستهلَك فعلاً."""
    remaining = amount
    for credit in CustomerCredit.objects.filter(customer_id=customer_id, remaining__gt=0).order_by(
        "created_at"
    ):
        if remaining <= 0:
            break
        take = min(credit.remaining, remaining)
        credit.remaining -= take
        credit.save(update_fields=["remaining"])
        CustomerCreditUse.objects.create(
            credit=credit, receipt=receipt, amount=take, sequence=next_sequence()
        )
        remaining -= take
    return amount - remaining


def rebuild_remaining(customer_id) -> tuple[int, int]:
    """remaining = amount − Σuses (صفر إن عُكس سند الرصيد).

    يعيد (مجموع المتاح، عدد الصفوف المصحَّحة).
    """
    total = 0
    fixed = 0
    for credit in CustomerCredit.objects.filter(customer_id=customer_id).select_related("receipt"):
        if credit.receipt.status == "reversed":
            expected = 0
        else:
            used = (
                CustomerCreditUse.objects.filter(credit=credit).aggregate(s=Sum("amount"))["s"] or 0
            )
            expected = credit.amount - used
        if credit.remaining != expected:
            credit.remaining = expected
            credit.save(update_fields=["remaining"])
            fixed += 1
        total += expected
    return total, fixed
