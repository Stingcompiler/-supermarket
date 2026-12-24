"""أعطال تظهر في متجر حقيقي: بحث فوق 60 صنفاً، تعديل العميل، وتقرير الربح بفواتير كثيرة."""

import sqlite3

import pytest
from django.db import connection

from backend.catalog.models import Product
from backend.core.models import AuditEvent
from backend.parties.models import Customer
from backend.services import posting
from tests.test_api import _client, _login, _post, staff  # noqa: F401

pytestmark = pytest.mark.django_db


def _patch(c, customer, body):
    return c.patch(f"/api/customers/{customer.id}/", body, content_type="application/json")


def _as(username, **cred):
    c = _client()
    _login(c, username, **cred)
    return c


def test_product_beyond_first_page_is_found_by_name_and_sku(staff):  # noqa: F811
    unit = staff["piece"]
    Product.objects.bulk_create(
        Product(sku=f"X{i:03}", name_ar=f"صنف {i:03}", base_unit=unit, sale_price=100)
        for i in range(70)
    )
    Product.objects.create(sku="ZZ", name_ar="يانسون", base_unit=unit, sale_price=100)
    c = _as("cashier", pin="1111")
    assert "ZZ" not in {p["sku"] for p in c.get("/api/products/").json()}
    for q in ("يانس", "zz"):
        assert [p["sku"] for p in c.get("/api/products/", {"q": q}).json()] == ["ZZ"]


def test_owner_enables_credit_raises_limit_and_audit_keeps_old_value(staff):  # noqa: F811
    customer = Customer.objects.create(name="زبون نقدي", phone="1")
    owner = _as("owner", password="pw-owner")
    r = _patch(owner, customer, {"credit_allowed": True, "credit_limit": 50_000, "credit_days": 15})
    assert r.status_code == 200, r.json()
    customer.refresh_from_db()
    assert (customer.credit_allowed, customer.credit_limit, customer.credit_days) == (
        True,
        50_000,
        15,
    )
    event = AuditEvent.objects.get(action="customer.update")
    assert event.target_id == customer.id and event.actor.username == "owner"
    assert (event.payload["credit_limit"], event.payload["credit_limit_before"]) == (50_000, 0)
    assert _patch(owner, customer, {"credit_limit": 50_000}).status_code == 200
    assert AuditEvent.objects.filter(action="customer.update").count() == 1  # لا تغيير لا سجل


def test_customer_edit_permissions(staff):  # noqa: F811
    customer = staff["customer"]
    cashier = _as("cashier", pin="1111")
    manager = _as("manager", pin="2222")
    for body in ({"name": "x"}, {"credit_allowed": False}, {"credit_limit": 1}, {}):
        assert _patch(cashier, customer, body).status_code == 403
    assert _patch(manager, customer, {"name": "أحمد علي", "phone": "09"}).status_code == 200
    # المدير بلا تفويض لا يمس الآجل، والرفض لا يحفظ جزءاً من الطلب
    assert _patch(manager, customer, {"name": "آخر", "credit_suspended": True}).status_code == 403
    assert _patch(manager, customer, {"credit_limit": 99}).status_code == 403
    owner = _as("owner", password="pw-owner")
    body = {"user_id": str(staff["users"]["manager"].id), "granted": True}
    owner.put(
        "/api/permissions/",
        {**body, "permission": "customer.credit"},
        content_type="application/json",
    )
    assert _patch(manager, customer, {"credit_suspended": True}).status_code == 200
    assert _patch(manager, customer, {"credit_limit": 99}).status_code == 403  # السقف للمالك
    customer.refresh_from_db()
    assert (customer.name, customer.credit_limit, customer.credit_suspended) == (
        "أحمد علي",
        10_000,
        True,
    )


def test_customer_edit_rejects_bad_values_and_warns_on_similar(staff):  # noqa: F811
    customer = staff["customer"]
    Customer.objects.create(name="سارة", phone="0999")
    owner = _as("owner", password="pw-owner")
    for body in ({"name": "  "}, {"credit_limit": -1}, {"credit_limit": 1.5}, {"credit_days": 0}):
        assert _patch(owner, customer, body).status_code == 400, body
    r = _patch(owner, customer, {"phone": "0999"})
    assert r.status_code == 409 and [s["name"] for s in r.json()["similar"]] == ["سارة"]
    r = _patch(owner, customer, {"phone": "0999", "confirm_similar": True})
    assert r.status_code == 200 and r.json()["phone"] == "0999"
    # حفظ اسمه نفسه لا يعدّه مشابهاً لنفسه
    assert _patch(owner, customer, {"name": customer.name}).status_code == 200


def test_customer_create_is_audited(staff):  # noqa: F811
    r = _post(_as("cashier", pin="1111"), "/api/customers/", {"name": "جديد"})
    assert r.status_code == 201
    assert str(AuditEvent.objects.get(action="customer.create").target_id) == r.json()["id"]


def test_gross_profit_with_more_invoices_than_sqlite_variables(staff):  # noqa: F811
    """الحد الحقيقي 32,766؛ يُخفَّض هنا إلى 20 ليُختبر السلوك نفسه بـ30 فاتورة."""
    owner, sugar = staff["users"]["owner"], staff["sugar"]
    posting.post_opening_stock(owner, sugar.id, 100_000, 1_000_000, "op")
    shift = str(posting.open_shift(owner, 0, "sh").document_id)
    for i in range(30):
        posting.post_sale(
            owner,
            posting.SaleInput(
                shift_id=shift,
                lines=[posting.LineInput(str(sugar.id), 1_000)],
                payments=[posting.PaymentInput(method="cash", amount=1_500)],
            ),
            f"s{i}",
        )
    c = _as("owner", password="pw-owner")
    raw, code = connection.connection, sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER
    before = raw.setlimit(code, 20)
    try:
        r = c.get("/api/reports/run/gross_profit/")
    finally:
        raw.setlimit(code, before)
    totals = r.json()["totals"]
    assert (totals["revenue"], totals["cost"], totals["gross"]) == (45_000, 30_000, 15_000)
