"""N-006: المصروفات والسحب من درج الوردية."""

import pytest
from django.test import Client

from backend.cash.models import CashMovement, Shift
from backend.services import posting as P
from backend.services.exceptions import (
    AlreadyReversed,
    InvalidDocument,
    PermissionDeniedError,
    ShiftError,
)
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def test_cash_out_affects_expected_cash_and_reverses(base):
    owner, cashier = base["users"]["owner"], base["users"]["cashier"]
    shift = Shift.objects.get(pk=P.open_shift(owner, 10_000, "shf").document_id)
    with pytest.raises(PermissionDeniedError):
        P.post_cash_out(cashier, shift.id, "expense", 500, "ثلج", "e0")
    with pytest.raises(InvalidDocument):
        P.post_cash_out(owner, shift.id, "expense", 500, "  ", "e1")
    with pytest.raises(InvalidDocument, match="أكبر من النقد"):
        P.post_cash_out(owner, shift.id, "withdrawal", 20_000, "سحب", "w0")
    e = P.post_cash_out(owner, shift.id, "expense", 1_500, "فاتورة كهرباء", "e2", category="كهرباء")
    w = P.post_cash_out(owner, shift.id, "withdrawal", 2_000, "سحب المالك", "w1")
    assert e.result["number"] == "EXP-000001" and w.result["number"] == "WDR-000001"
    assert sum(m.amount for m in CashMovement.objects.filter(shift=shift)) == 6_500
    P.reverse_cash_out(owner, e.document_id, "مكرر", "er")
    assert sum(m.amount for m in CashMovement.objects.filter(shift=shift)) == 8_000
    with pytest.raises(AlreadyReversed):
        P.reverse_cash_out(owner, e.document_id, "مرة أخرى", "er2")
    summary = P.close_shift(owner, shift.id, 8_000, "c").result
    assert (summary["expenses"], summary["withdrawals"], summary["expected_cash"]) == (
        0,
        -2_000,
        8_000,
    )
    with pytest.raises(ShiftError):
        P.reverse_cash_out(owner, w.document_id, "بعد الإغلاق", "wr")


def test_cash_out_api(base):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    c.post(
        "/api/auth/login/",
        {"username": "manager", "password": "pw-manager"},
        content_type="application/json",
    )
    assert (
        c.post(
            "/api/cash-outs/",
            {"kind": "expense", "amount": 100, "reason": "x"},
            content_type="application/json",
            headers={"Idempotency-Key": "a"},
        ).status_code
        == 422
    )  # لا وردية
    c.post(
        "/api/shift/open/",
        {"opening_cash": 1_000},
        content_type="application/json",
        headers={"Idempotency-Key": "s"},
    )
    r = c.post(
        "/api/cash-outs/",
        {"kind": "expense", "amount": 100, "reason": "ثلج", "category": "متفرقات"},
        content_type="application/json",
        headers={"Idempotency-Key": "b"},
    )
    assert r.status_code == 201 and r.json()["result"]["drawer_after"] == 900
    rows = c.get("/api/cash-outs/").json()
    assert rows[0]["number"] == "EXP-000001"
    assert c.get("/api/shift/current/").json()["shift"]["expected_cash"] == 900
