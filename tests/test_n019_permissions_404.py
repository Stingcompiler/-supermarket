"""N-019 (إعادة مراجعة بوابة 4، 2026-11-05). كُتبت لتفشل قبل الإصلاح (خطة المراجعة 6).

4-S3 النواة لا تحترم تفويضاً موجباً قديماً أو مستعاداً لصلاحية غير قابلة للتفويض؛ السحب يبقى نافذاً.
4-S4 معرّف غير موجود في مسارات الديون والصلاحيات يرد 4xx لا 500، ولا يُكتب شيء.
"""

import uuid

import pytest

from backend.accounts.models import RolePermission, UserPermission
from backend.accounts.permissions import CATALOG, effective_perms, has_perm
from backend.ledger.models import CustomerReceipt
from backend.services import posting as P
from backend.services.exceptions import PermissionDeniedError
from tests.test_review_gate3_fixes import _client

pytestmark = pytest.mark.django_db

NON_DELEGABLE = sorted(code for code, (_n, _r, delegable) in CATALOG.items() if not delegable)


# ---------- 4-S3: صف تفويض قديم لا يمنح غير القابلة للتفويض ----------


@pytest.mark.parametrize("code", NON_DELEGABLE)
def test_stale_positive_override_of_non_delegable_is_ignored(base, code):
    owner, cashier = base["users"]["owner"], base["users"]["cashier"]
    RolePermission.objects.create(
        role_id="cashier", permission_id=code, granted=True, changed_by=owner
    )
    assert not has_perm(cashier, code)
    RolePermission.objects.all().delete()
    UserPermission.objects.create(user=cashier, permission_id=code, granted=True, granted_by=owner)
    assert not has_perm(cashier, code)
    assert code not in effective_perms(cashier)


def test_stale_waive_grant_does_not_let_a_cashier_waive_in_the_core(base):
    owner, cashier, customer = base["users"]["owner"], base["users"]["cashier"], base["customer"]
    RolePermission.objects.create(
        role_id="cashier", permission_id="debt.waive", granted=True, changed_by=owner
    )
    UserPermission.objects.create(
        user=cashier, permission_id="opening_balance.post", granted=True, granted_by=owner
    )
    with pytest.raises(PermissionDeniedError):
        P.waive_debt(cashier, customer.id, 100, "سبب", "w")
    assert not CustomerReceipt.objects.filter(kind="write_off").exists()


def test_defaults_and_revocations_of_non_delegable_still_apply(base):
    owner, manager = base["users"]["owner"], base["users"]["manager"]
    assert has_perm(manager, "settings.identity")  # افتراضي الدور يبقى
    UserPermission.objects.create(
        user=manager, permission_id="settings.identity", granted=True, granted_by=owner
    )
    assert has_perm(manager, "settings.identity")
    UserPermission.objects.all().delete()
    RolePermission.objects.create(
        role_id="manager", permission_id="settings.identity", granted=False, changed_by=owner
    )
    assert not has_perm(manager, "settings.identity")  # السحب نافذ
    # الصلاحيات القابلة للتفويض تُمنح كما كانت
    RolePermission.objects.create(
        role_id="cashier", permission_id="sale.return", granted=True, changed_by=owner
    )
    assert has_perm(base["users"]["cashier"], "sale.return")


# ---------- 4-S4: معرّف غير موجود → 4xx ----------


def _post(c, url, body, key="k"):
    return c.post(url, body, content_type="application/json", headers={"Idempotency-Key": key})


def test_unknown_ids_on_debt_and_permission_paths_are_4xx(base):
    c = _client("owner", password="pw-owner")
    ghost = str(uuid.uuid4())
    cases = [
        ("post", f"/api/customers/{ghost}/receipts/", {"amount": 100, "method": "bank"}),
        ("post", f"/api/customers/{ghost}/waive/", {"amount": 100, "reason": "س"}),
        ("post", f"/api/customers/{ghost}/apply-credit/", {"amount": 100}),
        (
            "post",
            "/api/opening-balances/",
            {"customer_id": ghost, "amount": 100, "as_of": "2026-11-01"},
        ),
        ("post", f"/api/receipts/{ghost}/reverse/", {"reason": "س"}),
        ("post", f"/api/bank-payments/{ghost}/decision/", {"decision": "confirm"}),
    ]
    for i, (_m, url, body) in enumerate(cases):
        r = _post(c, url, body, key=f"k{i}")
        assert 400 <= r.status_code < 500, (url, r.status_code, r.content)
        assert r.json().get("error"), (url, r.content)
    for body in (
        {"user_id": ghost, "permission": "sale.return", "granted": True},
        {"user_id": "not-a-uuid", "permission": "sale.return", "granted": True},
        {"role": "ghost", "permission": "sale.return", "granted": True},
        {"role": "ghost", "permission": "sale.return", "granted": None},
    ):
        r = c.put("/api/permissions/", body, content_type="application/json")
        assert 400 <= r.status_code < 500, (body, r.status_code, r.content)
    assert not RolePermission.objects.filter(role_id="ghost").exists()
    assert not UserPermission.objects.exists()
