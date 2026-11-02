"""3.5: الموردون والمسودات — لا مساس بالمخزون ولا الأرصدة قبل الاعتماد."""

import pytest
from django.test import Client

from backend.inventory.models import Adjustment, InventoryCount, StockBalance, StockMovement
from backend.purchases.models import Purchase
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username="owner", **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": username, **(cred or {"password": "pw-owner"})},
        content_type="application/json",
    )
    assert r.status_code == 200
    return c


def _j(c, method, url, body=None):
    return getattr(c, method)(url, body or {}, content_type="application/json")


def test_purchase_draft_lifecycle_touches_nothing(base):
    c = _client()
    posting.post_opening_stock(base["users"]["owner"], base["sugar"].id, 5_000, 1_000_000, "op")
    moves = StockMovement.objects.count()
    s = _j(c, "post", "/api/suppliers/", {"name": "شركة كنانة", "phone": "0155"}).json()
    body = {
        "supplier_id": s["id"],
        "supplier_ref": "INV-9",
        "invoice_date": "2026-11-02",
        "lines": [
            {
                "product_id": str(base["sugar"].id),
                "qty_milli": 2_000,
                "product_unit_id": str(base["sugar_carton"].id),
                "unit_cost": 15_000,
            },
            {"product_id": str(base["lentils"].id), "qty_milli": 2_500, "unit_cost": 1_900},
        ],
    }
    r = _j(c, "post", "/api/purchases/", body)
    assert r.status_code == 201, r.json()
    p = r.json()
    assert p["status"] == "draft" and p["number"] is None
    assert p["total"] == 2 * 15_000 + 4_750
    # تعديل المسودة
    body["lines"] = body["lines"][:1]
    r = _j(c, "put", f"/api/purchases/{p['id']}/", {"lines": body["lines"], "note": "معدّلة"})
    assert r.json()["total"] == 30_000 and len(r.json()["lines"]) == 1
    # لا مساس بالمخزون
    assert StockMovement.objects.count() == moves
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 5_000
    # أخطاء البنود ترجع المسودة كما كانت
    bad = {"lines": [{"product_id": str(base["sugar"].id), "qty_milli": 1_500, "unit_cost": 10}]}
    assert _j(c, "put", f"/api/purchases/{p['id']}/", bad).status_code == 422
    assert Purchase.objects.get(pk=p["id"]).lines.count() == 1
    assert (
        _j(
            c,
            "put",
            f"/api/purchases/{p['id']}/",
            {
                "lines": [
                    {"product_id": str(base["sugar"].id), "qty_milli": 1_000, "unit_cost": 12.5}
                ]
            },
        ).status_code
        == 422
    )
    # حذف المسودة
    assert c.delete(f"/api/purchases/{p['id']}/").status_code == 200
    assert not Purchase.objects.exists()


def test_return_draft_requires_posted_purchase(base):
    c = _client()
    s = _j(c, "post", "/api/suppliers/", {"name": "مورد"}).json()
    p = _j(
        c,
        "post",
        "/api/purchases/",
        {
            "supplier_id": s["id"],
            "lines": [
                {"product_id": str(base["sugar"].id), "qty_milli": 1_000, "unit_cost": 1_000}
            ],
        },
    ).json()
    r = _j(
        c, "post", "/api/purchase-returns/", {"purchase_id": p["id"], "reason": "تالف", "lines": []}
    )
    assert r.status_code == 422 and "معتمدة" in r.json()["detail"]


def test_inventory_count_session_snapshot_and_counted_only_by_human(base):
    c = _client()
    posting.post_opening_stock(base["users"]["owner"], base["sugar"].id, 7_000, 1_000_000, "op")
    r = _j(
        c,
        "post",
        "/api/inventory/counts/",
        {"product_ids": [str(base["sugar"].id), str(base["lentils"].id)]},
    )
    assert r.status_code == 201
    count = r.json()
    lines = {ln["product"]: ln for ln in count["lines"]}
    assert lines["سكر 1 كجم"]["system_qty_milli"] == 7_000
    assert all(ln["counted_qty_milli"] is None for ln in count["lines"])  # النظام لا يملأ المعدود
    assert _j(c, "post", "/api/inventory/counts/", {}).status_code == 409  # جلسة واحدة مفتوحة
    sugar_line = lines["سكر 1 كجم"]["id"]
    r = _j(
        c,
        "put",
        f"/api/inventory/counts/{count['id']}/",
        {"lines": [{"id": sugar_line, "counted_qty_milli": 6_000, "reason": "damaged"}]},
    )
    got = next(ln for ln in r.json()["lines"] if ln["id"] == sugar_line)
    assert got["diff_milli"] == -1_000 and got["reason"] == "damaged"
    assert (
        _j(
            c,
            "put",
            f"/api/inventory/counts/{count['id']}/",
            {"lines": [{"id": sugar_line, "counted_qty_milli": 6_500}]},
        ).status_code
        == 422
    )
    assert StockBalance.objects.get(product=base["sugar"]).qty_milli == 7_000
    assert c.delete(f"/api/inventory/counts/{count['id']}/").status_code == 200
    assert InventoryCount.objects.get().status == "cancelled"


def test_adjustment_draft_reasons(base):
    c = _client()
    url = "/api/inventory/adjustments/"
    assert (
        _j(
            c,
            "post",
            url,
            {"product_id": str(base["sugar"].id), "qty_milli": -1_000, "reason": "count"},
        ).status_code
        == 422
    )
    assert (
        _j(
            c,
            "post",
            url,
            {"product_id": str(base["sugar"].id), "qty_milli": -1_000, "reason": "other"},
        ).status_code
        == 422
    )
    r = _j(
        c,
        "post",
        url,
        {"product_id": str(base["sugar"].id), "qty_milli": -2_000, "reason": "expired"},
    )
    assert r.status_code == 201 and r.json()["status"] == "draft"
    assert not StockMovement.objects.filter(kind="adjustment").exists()
    assert c.delete(f"{url}{r.json()['id']}/").status_code == 200
    assert not Adjustment.objects.exists()


def test_permissions_for_purchases_and_counts(base):
    from backend.api.auth import set_pin

    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    cashier = _client("cashier", pin="1111")
    manager = _client("manager", password="pw-manager")
    assert _j(cashier, "post", "/api/suppliers/", {"name": "x"}).status_code == 403
    assert _j(manager, "post", "/api/suppliers/", {"name": "x"}).status_code == 403  # بتفويض فقط
    assert _j(cashier, "post", "/api/inventory/counts/", {}).status_code == 403
    assert _j(manager, "get", "/api/inventory/adjustments/").status_code == 200
