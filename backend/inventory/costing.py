"""المتوسط المرجّح المتحرك (ملف محمي — Fable فقط).

كل القيم أعداد صحيحة: الكميات بوحدة الألف، تكلفة الوحدة بالجنيه × 1000.
- الاستلام (opening/purchase) يحدّث المتوسط: (qty×avg + in_qty×in_cost) / (qty + in_qty).
- الصرف (sale) يخرج بالمتوسط الحالي ولا يغيّره.
- الإرجاع من بيع يعود بتكلفة البيع الأصلية ويُعامل كاستلام بتلك التكلفة.
التقريب ROUND_HALF_UP إلى أقرب ألف جنيه.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from backend.core.money import check_milli


@dataclass(frozen=True)
class Balance:
    qty_milli: int
    avg_cost_milli: int


def receive(balance: Balance, qty_milli: int, cost_milli: int) -> Balance:
    """استلام كمية بتكلفة وحدة معلومة؛ يعيد الرصيد الجديد بالمتوسط المحدَّث."""
    check_milli(qty_milli)
    check_milli(cost_milli, name="cost_milli")
    if qty_milli == 0:
        return balance
    if balance.qty_milli <= 0:
        # لا رصيد (أو رصيد سالب مسموح به لاحقاً): المتوسط = تكلفة الاستلام
        return Balance(balance.qty_milli + qty_milli, cost_milli)
    total_value = (
        Decimal(balance.qty_milli) * balance.avg_cost_milli + Decimal(qty_milli) * cost_milli
    )
    new_qty = balance.qty_milli + qty_milli
    avg = (total_value / Decimal(new_qty)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return Balance(new_qty, int(avg))


def issue(balance: Balance, qty_milli: int) -> tuple[Balance, int]:
    """صرف كمية؛ يعيد (الرصيد الجديد، تكلفة الوحدة المستخدمة)."""
    check_milli(qty_milli)
    return Balance(balance.qty_milli - qty_milli, balance.avg_cost_milli), balance.avg_cost_milli
