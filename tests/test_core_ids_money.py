"""2أ.1: uuid7 والمال."""

from decimal import Decimal

import pytest

from backend.core import money
from backend.core.ids import uuid7


def test_uuid7_version_and_monotonic():
    ids = [uuid7() for _ in range(2000)]
    assert all(u.version == 7 for u in ids)
    assert all(u.variant == "specified in RFC 4122" for u in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


def test_amount_rejects_float_bool_negative():
    for bad in (1.0, Decimal("1"), True, "5"):
        with pytest.raises(money.MoneyError):
            money.check_amount(bad)
    with pytest.raises(money.MoneyError):
        money.check_amount(-1)
    assert money.check_amount(-1, allow_negative=True) == -1


def test_line_total_rounding():
    assert money.line_total(2_000, 1_500) == 3_000
    assert money.line_total(750, 2_400) == 1_800
    assert money.line_total(333, 1_000) == 333
    assert money.line_total(1, 500) == 1  # 0.5 → 1 (نصف لأعلى)
    assert money.line_total(1, 499) == 0


def test_line_cost():
    # 2.5 وحدة × تكلفة 1,234.567 جنيه = 3,086.4175 → 3,086
    assert money.line_cost(2_500, 1_234_567) == 3_086
    assert money.line_cost(-1_000, 1_000_000) == -1_000
