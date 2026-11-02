"""المرحلة 7، الدفعة 2: سبب اعتماد المشرف يُسجَّل مع من أجاز (سجل العمليات والتنبيه)."""

import pytest
from django.test import Client

from backend.alerts.models import AlertOccurrence
from backend.api.auth import set_pin
from backend.core.models import AuditEvent
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def test_supervisor_reason_recorded_with_approver(base):
    for u, pin in (("cashier", "1111"), ("manager", "2222")):
        set_pin(base["users"][u], pin)
        base["users"][u].save()
    posting.post_opening_stock(base["users"]["owner"], base["sugar"].id, 20_000, 1_000_000, "op")
    c = _client("cashier", pin="1111")
    c.post(
        "/api/shift/open/",
        {"opening_cash": 0},
        content_type="application/json",
        headers={"Idempotency-Key": "sh"},
    )
    r = c.post(
        "/api/sales/",
        {
            "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 10_000}],
            "payments": [{"method": "credit", "amount": 15_000}],
            "customer_id": str(base["customer"].id),
            "supervisor": {
                "username": "manager",
                "pin": "2222",
                "reason": "عميل دائم يسدد أسبوعياً",
            },
        },
        content_type="application/json",
        headers={"Idempotency-Key": "s1"},
    )
    assert r.status_code == 201, r.json()
    ev = AuditEvent.objects.get(action="sale.supervisor_approval")
    assert ev.payload["reason"] == "عميل دائم يسدد أسبوعياً"
    assert ev.payload["approved_by"] == base["users"]["manager"].display_name
    assert ev.actor == base["users"]["cashier"]
    occ = AlertOccurrence.objects.get(rule_id="credit_over_limit")
    assert occ.detail["reason"] == "عميل دائم يسدد أسبوعياً"
