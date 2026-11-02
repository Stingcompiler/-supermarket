"""3.6: سجل العمليات مرتب بالتسلسل، بتصفية، وللمالك/المدير فقط."""

import pytest
from django.test import Client

from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, password):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    assert (
        c.post(
            "/api/auth/login/",
            {"username": username, "password": password},
            content_type="application/json",
        ).status_code
        == 200
    )
    return c


def test_audit_orders_by_sequence_and_filters(base):
    owner = base["users"]["owner"]
    posting.post_opening_stock(owner, base["sugar"].id, 1_000, 1_000_000, "op")
    c = _client("owner", "pw-owner")
    c.patch(
        f"/api/products/{base['sugar'].id}/", {"sale_price": 1_600}, content_type="application/json"
    )
    c.post("/api/suppliers/", {"name": "م"}, content_type="application/json")
    rows = c.get("/api/audit/").json()["results"]
    seqs = [r["sequence"] for r in rows]
    assert seqs == sorted(seqs, reverse=True)
    actions = [r["action"] for r in rows]
    assert actions[:3] == ["supplier.create", "catalog.product.update", "stock.opening"]
    only = c.get("/api/audit/?action=catalog.").json()["results"]
    assert {r["action"] for r in only} == {"catalog.product.update"}
    assert only[0]["payload"]["sale_price"] == [1_500, 1_600]
    assert c.get("/api/audit/?from=bad").status_code == 422


def test_audit_permission(base):
    assert _client("manager", "pw-manager").get("/api/audit/").status_code == 200
    assert _client("reports", "pw-reports").get("/api/audit/").status_code == 403
