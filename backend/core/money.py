"""المال والكميات: أعداد صحيحة فقط.

- المبالغ بالجنيه (`scale=0`): int.
- الكميات والتكلفة بوحدة الألف (`scale=3`): int (qty_milli, cost_milli).
الحسابات الوسيطة بـDecimal ثم تقريب موثّق (نصف الجنيه لأعلى، ROUND_HALF_UP).
"""

from decimal import ROUND_HALF_UP, Decimal

MILLI = 1000


class MoneyError(ValueError):
    pass


def check_amount(value, *, allow_negative: bool = False, name: str = "amount") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MoneyError(f"{name} يجب أن يكون عدداً صحيحاً بالجنيه، لا {type(value).__name__}")
    if value < 0 and not allow_negative:
        raise MoneyError(f"{name} لا يكون سالباً")
    return value


def check_milli(value, *, allow_negative: bool = False, name: str = "qty_milli") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise MoneyError(f"{name} يجب أن يكون عدداً صحيحاً بوحدة الألف")
    if value < 0 and not allow_negative:
        raise MoneyError(f"{name} لا يكون سالباً")
    return value


def round_to_pound(value: Decimal) -> int:
    """تقريب موثّق: نصف الجنيه فأعلى يُجبر لأعلى."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def line_total(qty_milli: int, unit_price: int) -> int:
    """إجمالي بند: الكمية (ألف) × سعر الوحدة (جنيه) → جنيه مقرّب."""
    check_milli(qty_milli)
    check_amount(unit_price)
    return round_to_pound(Decimal(qty_milli) * Decimal(unit_price) / Decimal(MILLI))


def line_cost(qty_milli: int, cost_milli: int) -> int:
    """تكلفة بند بالجنيه من كمية (ألف) × تكلفة الوحدة (جنيه×ألف)."""
    check_milli(qty_milli, allow_negative=True)
    check_milli(cost_milli, name="cost_milli")
    return round_to_pound(Decimal(qty_milli) * Decimal(cost_milli) / Decimal(MILLI * MILLI))
