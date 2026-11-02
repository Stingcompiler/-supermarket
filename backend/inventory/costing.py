"""المتوسط المرجّح المتحرك (ملف محمي — Fable فقط).

كل القيم أعداد صحيحة: الكميات بوحدة الألف، تكلفة الوحدة الأساسية بالجنيه × 1000.
- الاستلام (opening/purchase/تسوية زيادة) يحدّث المتوسط:
  (qty×avg + in_qty×in_cost) / (qty + in_qty).
- الصرف (sale/تسوية نقص) يخرج بالمتوسط الحالي ولا يغيّره.
- عكس البيع يعود بتكلفة البيع الأصلية ويُعامل كاستلام بتلك التكلفة.
- مرتجع الشراء يخرج بتكلفة الاستلام الأصلية (لا بالمتوسط) فيُعاد حساب المتوسط للمتبقي.
- الرصيد السالب: ممنوع إلا بسماح صريح؛ حينها الصرف بآخر متوسط معروف ويُعلَّم مؤقتاً.
التقريب ROUND_HALF_UP إلى أقرب ألف جنيه.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from backend.core.money import MILLI, check_milli


class InsufficientStockError(ValueError):
    def __init__(self, available: int, requested: int):
        super().__init__("الكمية غير متوفرة")
        self.available = available
        self.requested = requested


@dataclass(frozen=True)
class Balance:
    qty_milli: int
    avg_cost_milli: int


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def receive(balance: Balance, qty_milli: int, cost_milli: int) -> Balance:
    """استلام كمية بتكلفة وحدة معلومة؛ يعيد الرصيد الجديد بالمتوسط المحدَّث."""
    check_milli(qty_milli)
    check_milli(cost_milli, name="cost_milli")
    if qty_milli == 0:
        return balance
    if balance.qty_milli <= 0:
        # لا رصيد (أو رصيد سالب مسموح به): المتوسط = تكلفة الاستلام
        return Balance(balance.qty_milli + qty_milli, cost_milli)
    total_value = (
        Decimal(balance.qty_milli) * balance.avg_cost_milli + Decimal(qty_milli) * cost_milli
    )
    new_qty = balance.qty_milli + qty_milli
    return Balance(new_qty, _round(total_value / Decimal(new_qty)))


def issue(balance: Balance, qty_milli: int, *, allow_negative: bool = False) -> tuple[Balance, int]:
    """صرف كمية؛ يعيد (الرصيد الجديد، تكلفة الوحدة المستخدمة). يرفض السالب ما لم يُسمح."""
    check_milli(qty_milli)
    if balance.qty_milli < qty_milli and not allow_negative:
        raise InsufficientStockError(balance.qty_milli, qty_milli)
    return Balance(balance.qty_milli - qty_milli, balance.avg_cost_milli), balance.avg_cost_milli


def remove_at_cost(balance: Balance, qty_milli: int, cost_milli: int) -> Balance:
    """إخراج كمية بتكلفة محددة (مرتجع شراء بتكلفة استلامه)؛ المتوسط يُعاد حسابه للمتبقي."""
    check_milli(qty_milli)
    check_milli(cost_milli, name="cost_milli")
    if balance.qty_milli < qty_milli:
        raise InsufficientStockError(balance.qty_milli, qty_milli)
    new_qty = balance.qty_milli - qty_milli
    if new_qty == 0:
        return Balance(0, balance.avg_cost_milli)
    remaining_value = (
        Decimal(balance.qty_milli) * balance.avg_cost_milli - Decimal(qty_milli) * cost_milli
    )
    if remaining_value < 0:
        remaining_value = Decimal(0)
    return Balance(new_qty, _round(remaining_value / Decimal(new_qty)))


def purchase_unit_cost_milli(unit_cost: int, factor_milli: int) -> int:
    """تكلفة الوحدة الأساسية (جنيه×1000) من سعر وحدة الشراء ومعاملها.

    كرتونة 12 عبوة بـ15,000 جنيه → 15,000 × 1000 / 12 = 1,250,000 (1,250 جنيه للعبوة).
    """
    check_milli(factor_milli, name="factor_milli")
    if factor_milli <= 0:
        raise ValueError("معامل التحويل يجب أن يكون موجباً")
    return _round(Decimal(unit_cost) * MILLI * MILLI / Decimal(factor_milli))
