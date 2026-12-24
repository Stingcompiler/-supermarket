"""قرار المالك 2026-12-24 (D-161): من فُوِّض `customer.credit` يغيّر سقف عميل قائم، ويُسجَّل."""

import pytest

from backend.core.models import AuditEvent
from tests.test_api import _client, _login, staff  # noqa: F401

pytestmark = pytest.mark.django_db


def _as(username, **cred):
    c = _client()
    _login(c, username, **cred)
    return c


def test_delegated_manager_changes_limit_until_delegation_is_withdrawn(staff):  # noqa: F811
    customer, manager_user = staff["customer"], staff["users"]["manager"]
    owner, manager = _as("owner", password="pw-owner"), _as("manager", pin="2222")
    url = f"/api/customers/{customer.id}/"

    def limit(value):
        return manager.patch(url, {"credit_limit": value}, content_type="application/json")

    def delegate(granted):
        body = {"user_id": str(manager_user.id), "permission": "customer.credit"}
        r = owner.put(
            "/api/permissions/", {**body, "granted": granted}, content_type="application/json"
        )
        assert r.status_code == 200

    assert limit(70_000).status_code == 403  # بلا تفويض
    delegate(True)
    r = limit(70_000)
    assert r.status_code == 200 and r.json()["credit_limit"] == 70_000
    event = AuditEvent.objects.get(action="customer.update")
    assert event.actor == manager_user
    assert (event.payload["credit_limit"], event.payload["credit_limit_before"]) == (70_000, 10_000)
    delegate(False)
    assert limit(90_000).status_code == 403
    customer.refresh_from_db()
    assert customer.credit_limit == 70_000
