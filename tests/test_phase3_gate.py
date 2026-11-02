"""بوابة المرحلة 3 عبر API: الصلاحيات بطلبات مباشرة، كرتونة/عبوة، ربح المستند القديم ثابت،
عكس إعادة التسعير يعيد الأسعار والسجل. إضافة إلى اعتماد المسودات ودفعات المورد والجرد.
"""

import pytest
from django.test import Client

from backend.api.auth import set_pin
from backend.cash.models import CashMovement
from backend.catalog.models import PriceHistory, Product
from backend.core.management.commands.rebuild_balances import rebuild
from backend.inventory.models import StockBalance
from backend.purchases.models import SupplierPayment
from backend.sales.models import Sale
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def _do(c, method, url, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(c, method)(url, body or {}, content_type="application/json", headers=headers)


@pytest.fixture
def owner(base):
    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    set_pin(base["users"]["manager"], "2222")
    base["users"]["manager"].save()
    return _client("owner", password="pw-owner")


def _receive(c, base, qty_cartons, cost):
    sup = _do(c, "post", "/api/suppliers/", {"name": "كنانة"}).json()
    draft = _do(
        c,
        "post",
        "/api/purchases/",
        {
            "supplier_id": sup["id"],
            "lines": [
                {
                    "product_id": str(base["sugar"].id),
                    "product_unit_id": str(base["sugar_carton"].id),
                    "qty_milli": qty_cartons * 1000,
                    "unit_cost": cost,
                }
            ],
        },
    ).json()
    r = _do(c, "post", f"/api/purchases/{draft['id']}/post/", key=f"pp-{draft['id']}")
    assert r.status_code == 200, r.json()
    return sup, r.json()


def test_gate_permissions_by_direct_api(owner, base):
    cashier = _client("cashier", pin="1111")
    manager = _client("manager", password="pw-manager")
    sup = _do(owner, "post", "/api/suppliers/", {"name": "م"}).json()
    draft = _do(
        owner,
        "post",
        "/api/purchases/",
        {
            "supplier_id": sup["id"],
            "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 1000, "unit_cost": 900}],
        },
    ).json()
    for client in (cashier, manager):
        assert (
            _do(client, "post", f"/api/purchases/{draft['id']}/post/", key="k1").status_code == 403
        )
        assert (
            _do(
                client, "post", "/api/reprice/jobs/", {"all": True, "mode": "percent", "value": 100}
            ).status_code
            == 403
        )
        assert (
            _do(client, "put", "/api/settings/store/", {"allow_negative_stock": True}).status_code
            == 403
        )
    # التفويض يفتح الاعتماد للمدير
    _do(
        owner,
        "put",
        "/api/permissions/",
        {
            "user_id": str(base["users"]["manager"].id),
            "permission": "purchase.manage",
            "granted": True,
        },
    )
    assert _do(manager, "post", f"/api/purchases/{draft['id']}/post/", key="k2").status_code == 200


def test_gate_carton_and_piece_through_purchase_and_sale(owner, base):
    _, posted = _receive(owner, base, 2, 15_000)  # كرتونتان × 12 عبوة
    bal = StockBalance.objects.get(product=base["sugar"])
    assert (bal.qty_milli, bal.avg_cost_milli) == (24_000, 1_250_000)
    _do(owner, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    r = _do(
        owner,
        "post",
        "/api/sales/",
        {
            "lines": [
                {
                    "product_id": str(base["sugar"].id),
                    "qty_milli": 1_000,
                    "product_unit_id": str(base["sugar_carton"].id),
                },
                {"product_id": str(base["sugar"].id), "qty_milli": 3_000},
            ],
            "payments": [{"method": "cash", "amount": 17_000 + 4_500}],
        },
        key="s",
    )
    assert r.status_code == 201, r.json()
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 24_000 - 12_000 - 3_000
    assert rebuild(apply=False)["ok"]


def test_gate_old_document_profit_fixed_after_purchase_price_change(owner, base):
    _receive(owner, base, 1, 12_000)  # 12 عبوة بتكلفة 1,000
    _do(owner, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    sale = _do(
        owner,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 4_000}],
            "payments": [{"method": "cash", "amount": 6_000}],
        },
        key="s1",
    ).json()["sale"]
    old_line = Sale.objects.get(pk=sale["id"]).lines.get()
    old_profit = old_line.total - old_line.base_qty_milli * old_line.cost_milli // 1_000_000
    assert old_profit == 6_000 - 4_000
    _receive(owner, base, 1, 24_000)  # سعر الشراء تضاعف: 2,000 للعبوة
    assert (
        StockBalance.objects.get(product=base["sugar"]).avg_cost_milli == 1_600_000
    )  # (8×1000+12×2000)/20
    old_line.refresh_from_db()
    assert old_line.total - old_line.base_qty_milli * old_line.cost_milli // 1_000_000 == old_profit


def test_gate_bulk_reprice_reverse_restores_prices_and_history(owner, base):
    c = owner
    before = {p.id: p.sale_price for p in Product.objects.all()}
    preview = _do(
        c,
        "post",
        "/api/reprice/preview/",
        {"all": True, "mode": "percent", "value": 100, "rounding": 50},
    ).json()
    assert preview["count"] == 3  # سكر، كرتونة السكر، عدس
    assert all(
        Product.objects.get(pk=p).sale_price == v for p, v in before.items()
    )  # المعاينة لا تكتب
    job = _do(
        c,
        "post",
        "/api/reprice/jobs/",
        {"all": True, "mode": "percent", "value": 100, "rounding": 50, "note": "زيادة شهرية"},
    ).json()
    assert job["changes"] == 3 and job["status"] == "applied"
    assert Product.objects.get(pk=base["sugar"].pk).sale_price == 1_650
    r = _do(c, "post", f"/api/reprice/jobs/{job['id']}/reverse/", {"reason": "خطأ"})
    assert r.status_code == 200 and r.json()["restored"] == 3 and r.json()["status"] == "reversed"
    assert {p.id: p.sale_price for p in Product.objects.all()} == before
    base["sugar_carton"].refresh_from_db()
    assert base["sugar_carton"].sale_price == 17_000
    assert PriceHistory.objects.filter(bulk_job_id=job["id"]).count() == 6  # 3 تنفيذ + 3 عكس
    assert _do(c, "post", f"/api/reprice/jobs/{job['id']}/reverse/").status_code == 409


def test_supplier_payment_return_and_statement(owner, base):
    c = owner
    sup, _ = _receive(c, base, 2, 15_000)  # مستحق 30,000
    purchase = _do(c, "get", f"/api/suppliers/{sup['id']}/").json()["purchases"][0]
    detail = _do(c, "get", f"/api/purchases/{purchase['id']}/").json()
    ret = _do(
        c,
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": purchase["id"],
            "reason": "تالف",
            "lines": [{"purchase_line_id": detail["lines"][0]["id"], "qty_milli": 1_000}],
        },
    ).json()
    r = _do(c, "post", f"/api/purchase-returns/{ret['id']}/post/", key="ret")
    assert r.status_code == 200 and r.json()["result"]["payable"] == 15_000
    # دفعة نقدية بلا وردية → 422 ولا مسودة يتيمة
    r = _do(
        c,
        "post",
        f"/api/suppliers/{sup['id']}/payments/",
        {"amount": 5_000, "method": "cash"},
        key="p0",
    )
    assert r.status_code == 422 and not SupplierPayment.objects.exists()
    shift = _do(c, "post", "/api/shift/open/", {"opening_cash": 20_000}, key="sh").json()["shift"]
    r = _do(
        c,
        "post",
        f"/api/suppliers/{sup['id']}/payments/",
        {"amount": 5_000, "method": "cash"},
        key="p1",
    )
    assert r.status_code == 201 and r.json()["result"]["payable"] == 10_000
    again = _do(
        c,
        "post",
        f"/api/suppliers/{sup['id']}/payments/",
        {"amount": 5_000, "method": "cash"},
        key="p1",
    )
    assert again.json()["replayed"] and SupplierPayment.objects.count() == 1
    assert (
        _do(
            c,
            "post",
            f"/api/suppliers/{sup['id']}/payments/",
            {"amount": 50_000, "method": "bank", "reference": "T"},
            key="p2",
        ).status_code
        == 422
    )
    st = _do(c, "get", f"/api/suppliers/{sup['id']}/statement/").json()
    assert [r["amount"] for r in st["rows"]] == [30_000, -15_000, -5_000]
    assert st["rows"][-1]["balance_after"] == 10_000 == st["supplier"]["payable"]
    assert sum(m.amount for m in CashMovement.objects.filter(shift_id=shift["id"])) == 15_000
    assert rebuild(apply=False)["ok"]


def test_count_and_adjustment_posting_via_api(owner, base):
    c = owner
    _receive(c, base, 1, 12_000)
    count = _do(
        c, "post", "/api/inventory/counts/", {"product_ids": [str(base["sugar"].id)]}
    ).json()
    line = count["lines"][0]
    _do(
        c,
        "put",
        f"/api/inventory/counts/{count['id']}/",
        {"lines": [{"id": line["id"], "counted_qty_milli": 10_000, "reason": "lost"}]},
    )
    r = _do(c, "post", f"/api/inventory/counts/{count['id']}/post/", key="cnt")
    assert r.status_code == 200 and r.json()["result"]["adjustments"][0]["diff_milli"] == -2_000
    adj = _do(
        c,
        "post",
        "/api/inventory/adjustments/",
        {"product_id": str(base["sugar"].id), "qty_milli": -1_000, "reason": "expired"},
    ).json()
    r = _do(c, "post", f"/api/inventory/adjustments/{adj['id']}/post/", key="adj")
    assert (
        r.status_code == 200 and StockBalance.objects.get(product=base["sugar"]).qty_milli == 9_000
    )
    r = _do(
        c,
        "post",
        f"/api/inventory/adjustments/{adj['id']}/reverse/",
        {"reason": "خطأ"},
        key="adj-r",
    )
    assert (
        r.status_code == 200 and StockBalance.objects.get(product=base["sugar"]).qty_milli == 10_000
    )
    assert rebuild(apply=False)["ok"]


def test_negative_stock_setting_and_supervisor_flow(owner, base):
    c = owner
    _receive(c, base, 1, 12_000)
    cashier = _client("cashier", pin="1111")
    _do(cashier, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    body = {
        "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 15_000}],
        "payments": [{"method": "cash", "amount": 22_500}],
    }
    r = _do(cashier, "post", "/api/sales/", body, key="n1")
    assert r.status_code == 422 and r.json()["error"] == "insufficient_stock"
    assert _do(c, "put", "/api/settings/store/", {"allow_negative_stock": True}).json()[
        "allow_negative_stock"
    ]
    assert cashier.get("/api/status/").json()["allow_negative_stock"] is True
    assert _do(cashier, "post", "/api/sales/", body, key="n2").status_code == 422  # بلا مشرف
    r = _do(
        cashier,
        "post",
        "/api/sales/",
        {**body, "supervisor": {"username": "manager", "pin": "2222"}},
        key="n3",
    )
    assert r.status_code == 201
    line = Sale.objects.get(pk=r.json()["sale"]["id"]).lines.get()
    assert line.cost_provisional is True
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == -3_000
