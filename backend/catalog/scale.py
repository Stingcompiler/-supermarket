"""تحليل باركود الموازين EAN-13: [بادئة 2 خانة][PLU][قيمة][تحقق].

القيمة وزن بالجرام أو سعر بالجنيه حسب إعداد المتجر. لا تُحسب هنا إلا الكمية للسلة؛
الإجمالي يعتمده الخادم عند البيع.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ScaleCode:
    prefix: str
    plu: str
    value: int
    mode: str  # weight | price


def ean13_valid(code: str) -> bool:
    if len(code) != 13 or not code.isdigit():
        return False
    digits = [int(d) for d in code]
    total = sum(d * (3 if i % 2 else 1) for i, d in enumerate(digits[:12]))
    return (10 - total % 10) % 10 == digits[12]


def parse(code: str, prefixes: str, plu_digits: int, mode: str) -> ScaleCode | None:
    code = code.strip()
    if not ean13_valid(code):
        return None
    allowed = {p.strip() for p in prefixes.split(",") if p.strip()}
    prefix = code[:2]
    if prefix not in allowed:
        return None
    plu = code[2 : 2 + plu_digits]
    value_digits = 10 - plu_digits
    if value_digits < 3:
        return None
    value = int(code[2 + plu_digits : 12])
    return ScaleCode(prefix=prefix, plu=plu, value=value, mode=mode)


def qty_milli_for(scale: ScaleCode, sale_price: int) -> int:
    """وزن بالجرام = qty_milli مباشرة (كجم × 1000). السعر → الكمية = السعر ÷ سعر الكيلو."""
    if scale.mode == "weight":
        return scale.value
    if sale_price <= 0:
        return 0
    return (scale.value * 1000 + sale_price // 2) // sale_price
