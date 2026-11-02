"""4ب: API المرتجع والرصيد المقدم والإعفاء والأرصدة الافتتاحية وتقارير الديون والإيصالات."""

import pytest
from django.test import Client

from backend.api.auth import set_pin
from backend.core import store_settings
from backend.ledger.models import CustomerReceipt
from backend.ledger.position import compute_position
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    assert (
        c.post(
            "/api/auth/login/", {"username": username, **cred}, content_type="application/json"
        ).status_code
        == 200
    )
    return c


def _do(c, method, url, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(c, method)(url, body or {}, content_type="application/json", headers=headers)


@pytest.fixture
def world(base):
    for u, pin in (("cashier", "1111"), ("manager", "2222")):
        set_pin(base["users"][u], pin)
        base["users"][u].save()
    posting.post_opening_stock(base["users"]["owner"], base["sugar"].id, 20_000, 1_000_000, "op")
    owner = _client("owner", password="pw-owner")
    _do(owner, "post", "/api/shift/open/", {"opening_cash": 5_000}, key="sh")
    sale = _do(
        owner,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 4_000}],
            "payments": [
                {"method": "cash", "amount": 2_000},
                {"method": "credit", "amount": 4_000},
            ],
            "customer_id": str(base["customer"].id),
        },
        key="s1",
    ).json()["sale"]
    return {**base, "owner": owner, "sale": sale}


def test_return_info_and_split_return(world):
    c, sale = world["owner"], world["sale"]
    info = c.get(f"/api/sales/{sale['id']}/return-info/").json()
    assert (info["unpaid"], info["refundable"]) == (4_000, 2_000)
    line = info["lines"][0]
    assert (line["returnable_milli"], line["unit_price"]) == (4_000, 1_500)
    body = {
        "lines": [{"sale_line_id": line["id"], "qty_milli": 2_000}],
        "reason": "تالف",
        "reduce_debt": 2_000,
        "cash_refund": 1_000,
    }
    r = _do(c, "post", f"/api/sales/{sale['id']}/returns/", body, key="ret1")
    assert r.status_code == 201, r.json()
    assert r.json()["result"]["total"] == 3_000
    info = c.get(f"/api/sales/{sale['id']}/return-info/").json()
    assert (
        info["lines"][0]["returnable_milli"] == 2_000
        and info["refundable"] == 1_000
        and info["unpaid"] == 2_000
    )
    assert len(info["returns"]) == 1
    bad = {**body, "reduce_debt": 0, "cash_refund": 3_000}  # فوق المدفوع المتبقي
    assert _do(c, "post", f"/api/sales/{sale['id']}/returns/", bad, key="ret2").status_code == 422
    cashier = _client("cashier", pin="1111")
    assert (
        _do(cashier, "post", f"/api/sales/{sale['id']}/returns/", body, key="ret3").status_code
        == 403
    )


def test_credit_apply_waive_and_reverse_via_api(world):
    c, cust = world["owner"], world["customer"]
    _do(
        c,
        "post",
        f"/api/customers/{cust.id}/receipts/",
        {"amount": 6_000, "method": "cash"},
        key="r1",
    )
    assert c.get(f"/api/customers/{cust.id}/credit/").json()["available"] == 2_000
    _do(
        c,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 1_000}],
            "payments": [{"method": "credit", "amount": 1_500}],
            "customer_id": str(cust.id),
        },
        key="s2",
    )
    r = _do(c, "post", f"/api/customers/{cust.id}/apply-credit/", {}, key="ap")
    assert r.status_code == 200 and r.json()["result"]["applied"] == 1_500
    assert compute_position(cust.id).credit == 500
    manager = _client("manager", password="pw-manager")
    _do(
        c,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 2_000}],
            "payments": [{"method": "credit", "amount": 3_000}],
            "customer_id": str(cust.id),
        },
        key="s3",
    )
    assert (
        _do(
            manager,
            "post",
            f"/api/customers/{cust.id}/waive/",
            {"amount": 500, "reason": "x"},
            key="w0",
        ).status_code
        == 403
    )
    r = _do(
        c,
        "post",
        f"/api/customers/{cust.id}/waive/",
        {"amount": 500, "reason": "خصم تسوية"},
        key="w1",
    )
    assert r.status_code == 200 and compute_position(cust.id).receivable == 2_500
    waiver = CustomerReceipt.objects.get(kind="write_off")
    r = _do(c, "post", f"/api/receipts/{waiver.id}/reverse/", {"reason": "خطأ"}, key="wr")
    assert r.status_code == 200 and compute_position(cust.id).receivable == 3_000


def test_opening_balance_owner_only(world):
    c, cust = world["owner"], world["customer"]
    manager = _client("manager", password="pw-manager")
    body = {
        "customer_id": str(cust.id),
        "amount": 2_500,
        "as_of": "2026-09-01",
        "note": "دفتر قديم",
    }
    assert _do(manager, "post", "/api/opening-balances/", body, key="o0").status_code == 403
    r = _do(c, "post", "/api/opening-balances/", body, key="o1")
    assert r.status_code == 201 and r.json()["result"]["balance_after"] == 4_000 + 2_500
    assert (
        _do(c, "post", "/api/opening-balances/", {**body, "amount": 12.5}, key="o2").status_code
        == 400
    )
    assert (
        _do(c, "post", "/api/opening-balances/", {**body, "as_of": "x"}, key="o3").status_code
        == 422
    )


def test_debt_reports(world):
    c, cust = world["owner"], world["customer"]
    _do(
        c,
        "post",
        f"/api/customers/{cust.id}/receipts/",
        {"amount": 1_000, "method": "cash"},
        key="r1",
    )
    _do(c, "post", f"/api/customers/{cust.id}/waive/", {"amount": 500, "reason": "تسوية"}, key="w1")
    col = c.get("/api/reports/collections/").json()["summary"]
    assert (col["collections"], col["with_sale"], col["write_offs"]) == (1_000, 2_000, 500)
    aging = c.get("/api/reports/aging/").json()
    assert aging["totals"]["total"] == 2_500 and aging["totals"]["not_due"] == 2_500
    assert c.get("/api/reports/write-offs/").json()[0]["amount"] == 500
    assert c.get("/api/reports/credit-balances/").json()["total"] == 0
    cashier = _client("cashier", pin="1111")
    assert cashier.get("/api/reports/aging/").status_code == 403


def test_payment_and_return_receipts_print(world, tmp_path, monkeypatch):
    c, cust, sale = world["owner"], world["customer"], world["sale"]
    monkeypatch.setenv("RAF_PRINT_FILE_DIR", str(tmp_path))
    store_settings.update(printer_id=f"file:{tmp_path}", paper_mm=58)
    rc = _do(
        c,
        "post",
        f"/api/customers/{cust.id}/receipts/",
        {"amount": 1_000, "method": "cash"},
        key="r1",
    ).json()
    r = _do(c, "post", f"/api/receipts/{rc['id']}/print/", {})
    assert r.status_code == 200 and open(r.json()["detail"], "rb").read().startswith(b"\x1b@")
    info = c.get(f"/api/sales/{sale['id']}/return-info/").json()
    ret = _do(
        c,
        "post",
        f"/api/sales/{sale['id']}/returns/",
        {
            "lines": [{"sale_line_id": info["lines"][0]["id"], "qty_milli": 1_000}],
            "reason": "x",
            "reduce_debt": 1_500,
        },
        key="rt",
    ).json()
    r = _do(c, "post", f"/api/sales-returns/{ret['id']}/print/", {"copy": True})
    assert r.status_code == 200


def test_sale_with_use_credit_via_api(world):
    c, cust = world["owner"], world["customer"]
    _do(
        c,
        "post",
        f"/api/customers/{cust.id}/receipts/",
        {"amount": 7_000, "method": "cash"},
        key="r1",
    )  # رصيد 3,000
    r = _do(
        c,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 1_000}],
            "payments": [{"method": "credit", "amount": 1_500}],
            "customer_id": str(cust.id),
            "use_credit": True,
        },
        key="s2",
    )
    assert r.status_code == 201 and r.json()["result"]["credit_used"] == 1_500
    pos = compute_position(cust.id)
    assert (pos.receivable, pos.credit) == (0, 1_500)
