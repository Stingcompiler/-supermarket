"""5.II: إعداد سياسة الاحتفاظ عبر API."""

import pytest
from django.test import Client

from backend.api.auth import set_pin
from backend.backup import retention
from backend.core import store_settings
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


@pytest.fixture(autouse=True)
def _default_policy():
    """settings.json مشترك لجلسة الاختبار؛ نعيد السياسة الافتراضية قبل كل اختبار وبعده."""
    store_settings.update(backup_retention=dict(retention.DEFAULT_POLICY))
    yield
    store_settings.update(backup_retention=dict(retention.DEFAULT_POLICY))


@pytest.fixture
def clients(base):
    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    return {
        "owner": _client("owner", password="pw-owner"),
        "cashier": _client("cashier", pin="1111"),
    }


def test_read_default_and_owner_updates_policy(clients):
    assert clients["cashier"].get("/api/backup/retention/").json() == {
        "daily": 7,
        "weekly": 4,
        "monthly": 3,
    }
    r = clients["owner"].put(
        "/api/backup/retention/",
        {"daily": 10, "weekly": 0, "monthly": 12},
        content_type="application/json",
    )
    assert r.status_code == 200 and r.json() == {"daily": 10, "weekly": 0, "monthly": 12}
    assert retention.from_settings() == retention.Policy(10, 0, 12)


def test_cashier_cannot_change_policy(clients):
    r = clients["cashier"].put(
        "/api/backup/retention/",
        {"daily": 1, "weekly": 1, "monthly": 1},
        content_type="application/json",
    )
    assert r.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"daily": -1, "weekly": 4, "monthly": 3},
        {"daily": 7, "weekly": "4", "monthly": 3},
        {"daily": 7, "weekly": 4},
        {"daily": True, "weekly": 4, "monthly": 3},
        {"daily": 7, "weekly": 4, "monthly": 1000},
    ],
)
def test_invalid_policy_rejected_and_unchanged(clients, body):
    r = clients["owner"].put("/api/backup/retention/", body, content_type="application/json")
    assert r.status_code == 422
    assert retention.from_settings() == retention.Policy()
