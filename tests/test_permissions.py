"""3.1: مصفوفة الصلاحيات (أمر العمل القسم 5) بطلبات API مباشرة، والتفويض والسحب."""

import pytest
from django.test import Client

from backend.accounts.models import RoleCode, User
from backend.accounts.permissions import CATALOG, has_perm
from backend.api.auth import set_pin
from backend.core.models import AuditEvent
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db

# أمر العمل القسم 5 كما هو: (صلاحية، كاشير، مدير) حيث المالك نعم دائماً
MATRIX = {
    "sale.post": (True, True),
    "shift.own": (True, True),
    "sale.discount_over_limit": (False, True),
    "sale.return": (False, True),
    "customer.create": (True, True),
    "customer.credit": (False, False),
    "cost.view": (False, False),
    "purchase.manage": (False, False),
    "catalog.reprice": (False, False),
    "backup.create": (False, True),
    "backup.restore": (False, False),
    "settings.identity": (False, True),
}


@pytest.fixture
def users(base):
    for key, pin in (("cashier", "1111"), ("manager", "2222")):
        set_pin(base["users"][key], pin)
        base["users"][key].save()
    stock = User.objects.create_user("stock", "المخزن", base["roles"]["stock"], "pw-stock")
    return {**base["users"], "stock": stock}


def test_seeded_permissions_match_catalog():
    from backend.accounts.models import Permission

    assert set(Permission.objects.values_list("code", flat=True)) == set(CATALOG)


@pytest.mark.parametrize("code,expected", MATRIX.items())
def test_work_order_matrix_defaults(users, code, expected):
    cashier, manager = expected
    assert has_perm(users["owner"], code) is True
    assert has_perm(users["cashier"], code) is cashier
    assert has_perm(users["manager"], code) is manager


def test_reports_and_stock_roles(users):
    assert has_perm(users["reports"], "reports.view") and not has_perm(
        users["reports"], "sale.post"
    )
    assert has_perm(users["stock"], "inventory.count") and has_perm(
        users["stock"], "catalog.manage"
    )
    assert not has_perm(users["stock"], "sale.post")


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def _post(c, url, body, key="k"):
    return c.post(url, body, content_type="application/json", headers={"Idempotency-Key": key})


def test_direct_api_calls_blocked_by_role_and_unblocked_by_delegation(users, base):
    owner = _client("owner", password="pw-owner")
    cashier = _client("cashier", pin="1111")
    stock = _client("stock", password="pw-stock")
    reports = _client("reports", password="pw-reports")

    # الكاشير: لا آجل ولا سقف ولا نسخة يدوية ولا إدارة موظفين
    r = _post(
        cashier, "/api/customers/", {"name": "x", "credit_allowed": True, "credit_limit": 100}
    )
    assert r.status_code == 403
    assert _post(cashier, "/api/backup/create/", {"destination": "local"}).status_code == 403
    assert (
        cashier.patch(
            f"/api/customers/{base['customer'].id}/",
            {"credit_limit": 1},
            content_type="application/json",
        ).status_code
        == 403
    )
    assert _post(cashier, "/api/staff/", {}).status_code == 403
    # المخزن والقارئ: لا بيع ولا وردية
    assert _post(stock, "/api/shift/open/", {"opening_cash": 0}).status_code == 403
    assert _post(reports, "/api/sales/", {"lines": [], "payments": []}).status_code == 403
    assert _post(reports, "/api/products/", {}).status_code == 403

    # المالك يفوّض الكاشير لتفعيل الآجل → يمر الفحص (201)
    r = owner.put(
        "/api/permissions/",
        {"user_id": str(users["cashier"].id), "permission": "customer.credit", "granted": True},
        content_type="application/json",
    )
    assert r.status_code == 200
    r = _post(
        cashier, "/api/customers/", {"name": "مفوَّض", "credit_allowed": True, "credit_limit": 100}
    )
    assert r.status_code == 201

    # سحب صلاحية افتراضية من دور الكاشير كله
    owner.put(
        "/api/permissions/",
        {"role": "cashier", "permission": "customer.create", "granted": False},
        content_type="application/json",
    )
    assert _post(cashier, "/api/customers/", {"name": "ممنوع"}).status_code == 403
    # إعادة الافتراضي
    owner.put(
        "/api/permissions/",
        {"role": "cashier", "permission": "customer.create", "granted": None},
        content_type="application/json",
    )
    assert _post(cashier, "/api/customers/", {"name": "مسموح مجدداً"}).status_code == 201
    assert AuditEvent.objects.filter(action__startswith="permission.").count() == 3


def test_non_delegable_and_owner_rules(users):
    owner = _client("owner", password="pw-owner")
    manager = _client("manager", password="pw-manager")
    body = {"user_id": str(users["manager"].id), "permission": "backup.restore", "granted": True}
    assert owner.put("/api/permissions/", body, content_type="application/json").status_code == 422
    body = {"role": "owner", "permission": "sale.post", "granted": False}
    assert owner.put("/api/permissions/", body, content_type="application/json").status_code == 422
    body = {"role": "cashier", "permission": "sale.post", "granted": False}
    assert (
        manager.put("/api/permissions/", body, content_type="application/json").status_code == 403
    )


def test_cost_hidden_without_permission(users, base):
    from backend.services import posting

    posting.post_opening_stock(users["owner"], base["sugar"].id, 1000, 1_234_000, "op")
    cashier = _client("cashier", pin="1111")
    owner = _client("owner", password="pw-owner")
    row = next(p for p in cashier.get("/api/products/").json() if p["sku"] == "SUG1")
    assert "avg_cost_milli" not in row
    row = next(p for p in owner.get("/api/products/").json() if p["sku"] == "SUG1")
    assert row["avg_cost_milli"] == 1_234_000


def test_staff_management(users):
    owner = _client("owner", password="pw-owner")
    cashier = users["cashier"]
    r = owner.patch(
        f"/api/staff/{cashier.id}/", {"is_active": False}, content_type="application/json"
    )
    assert r.status_code == 200 and r.json()["is_active"] is False
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    assert (
        c.post(
            "/api/auth/login/",
            {"username": "cashier", "pin": "1111"},
            content_type="application/json",
        ).status_code
        == 401
    )
    owner.patch(
        f"/api/staff/{cashier.id}/",
        {"is_active": True, "pin": "4321"},
        content_type="application/json",
    )
    _client("cashier", pin="4321")
    assert (
        owner.patch(
            f"/api/staff/{users['owner'].id}/",
            {"is_active": False},
            content_type="application/json",
        ).status_code
        == 422
    )
    assert User.objects.filter(role_id=RoleCode.CASHIER).count() == 1  # لا حذف
