"""2أ.5: المتوسط المرجّح المتحرك."""

import pytest

from backend.core.money import MoneyError
from backend.inventory import costing as c


def test_first_receipt_sets_average():
    assert c.receive(c.Balance(0, 0), 10_000, 1_000_000) == c.Balance(10_000, 1_000_000)


def test_weighted_average_rounds_half_up():
    # 10 وحدات بـ1,000 + 5 وحدات بـ1,300 = 16,500 / 15 = 1,100
    bal = c.receive(c.Balance(10_000, 1_000_000), 5_000, 1_300_000)
    assert bal == c.Balance(15_000, 1_100_000)
    # 1 × 1,000 + 2 × 1,000.001 → 1,000.000667 → 1,000.001 (ألف جنيه)
    bal = c.receive(c.Balance(1_000, 1_000_000), 2_000, 1_000_001)
    assert bal.avg_cost_milli == 1_000_001


def test_issue_keeps_average():
    bal, cost = c.issue(c.Balance(15_000, 1_100_000), 4_000)
    assert bal == c.Balance(11_000, 1_100_000) and cost == 1_100_000


def test_negative_inputs_rejected():
    with pytest.raises(MoneyError):
        c.receive(c.Balance(0, 0), -1, 5)
    with pytest.raises(MoneyError):
        c.issue(c.Balance(0, 0), -1)
