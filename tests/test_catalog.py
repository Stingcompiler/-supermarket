"""3.3: الكتالوج — كرتونة/عبوة، باركود الموازين، تاريخ الأسعار، الأرشفة."""

import pytest
from django.test import Client

from backend.catalog import scale
from backend.catalog.models import PriceHistory
from backend.inventory.models import StockBalance
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _ean13(body12: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body12))
    return body12 + str((10 - total % 10) % 10)


def test_ean13_and_scale_parse():
    code = _ean13("21" + "00042" + "01250")  # بادئة 21، PLU 00042، 1,250 جرام
    assert scale.ean13_valid(code)
    assert not scale.ean13_valid(code[:-1] + str((int(code[-1]) + 1) % 10))
    parsed = scale.parse(code, "20,21", 5, "weight")
    assert parsed == scale.ScaleCode(prefix="21", plu="00042", value=1250, mode="weight")
    assert scale.qty_milli_for(parsed, 2400) == 1250
    assert scale.parse(code, "20", 5, "weight") is None  # بادئة غير مفعّلة
    priced = scale.parse(_ean13("20" + "00042" + "03000"), "20", 5, "price")
    assert scale.qty_milli_for(priced, 2400) == 1250  # 3,000 ÷ 2,400 = 1.25 كجم


def _client(base):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    return c


def test_carton_barcode_and_sale_through_unit(base):
    c = _client(base)
    sugar = base["sugar"]
    posting.post_opening_stock(base["users"]["owner"], sugar.id, 30_000, 1_000_000, "op")
    r = c.post(
        f"/api/products/{sugar.id}/units/",
        {
            "unit_name": "شوال",
            "factor_milli": 10_000,
            "sale_price": 14_000,
            "barcode": "CTN-SUG-10",
        },
        content_type="application/json",
    )
    assert r.status_code == 201, r.json()
    lookup = c.get("/api/products/barcode/CTN-SUG-10/").json()
    assert lookup["product_unit_id"]
    unit = next(u for u in lookup["units"] if u["id"] == lookup["product_unit_id"])
    assert (unit["factor_milli"], unit["sale_price"]) == (10_000, 14_000)
    # الوحدة الأساسية لا تُضاف مرة أخرى، والمعامل الكسري ممنوع لغير الموزون
    assert (
        c.post(
            f"/api/products/{sugar.id}/units/",
            {"unit_name": "نصف", "factor_milli": 500, "sale_price": 1},
            content_type="application/json",
        ).status_code
        == 422
    )

    c.post(
        "/api/shift/open/",
        {"opening_cash": 0},
        content_type="application/json",
        headers={"Idempotency-Key": "sh"},
    )
    r = c.post(
        "/api/sales/",
        {
            "lines": [
                {
                    "product_id": str(sugar.id),
                    "qty_milli": 2_000,
                    "product_unit_id": lookup["product_unit_id"],
                }
            ],
            "payments": [{"method": "cash", "amount": 28_000}],
        },
        content_type="application/json",
        headers={"Idempotency-Key": "s1"},
    )
    assert r.status_code == 201, r.json()
    assert StockBalance.objects.get(product=sugar).qty_milli == 10_000  # 30 − 2 × 10


def test_scale_barcode_lookup_returns_embedded_quantity(base):
    c = _client(base)
    lentils = base["lentils"]
    assert (
        c.patch(
            f"/api/products/{lentils.id}/", {"scale_plu": "00042"}, content_type="application/json"
        ).status_code
        == 200
    )
    code = _ean13("21" + "00042" + "00750")
    r = c.get(f"/api/products/barcode/{code}/").json()
    assert r["id"] == str(lentils.id) and r["qty_milli"] == 750 and r["scale"]["mode"] == "weight"
    assert (
        c.put(
            "/api/settings/scale/",
            {"prefixes": "2x", "plu_digits": 5, "mode": "weight"},
            content_type="application/json",
        ).status_code
        == 422
    )
    c.put(
        "/api/settings/scale/",
        {"prefixes": "20", "plu_digits": 5, "mode": "price"},
        content_type="application/json",
    )
    r = c.get(f"/api/products/barcode/{_ean13('20' + '00042' + '01200')}/").json()
    assert r["qty_milli"] == 500  # 1,200 ÷ 2,400


def test_price_change_recorded_with_reason_and_user(base):
    c = _client(base)
    sugar = base["sugar"]
    r = c.patch(
        f"/api/products/{sugar.id}/",
        {"sale_price": 1_700, "reason": "زيادة المورد"},
        content_type="application/json",
    )
    assert r.status_code == 200 and r.json()["sale_price"] == 1_700
    h = PriceHistory.objects.get()
    assert (h.old_price, h.new_price, h.reason, h.changed_by.username, h.source) == (
        1_500,
        1_700,
        "زيادة المورد",
        "owner",
        "manual",
    )
    assert (
        c.patch(
            f"/api/products/{sugar.id}/", {"sale_price": 12.5}, content_type="application/json"
        ).status_code
        == 422
    )
    detail = c.get(f"/api/products/{sugar.id}/").json()
    assert detail["price_history"][0]["new"] == 1_700


def test_archive_hides_from_sale_lists(base):
    c = _client(base)
    sugar = base["sugar"]
    c.post(
        f"/api/products/{sugar.id}/barcodes/", {"code": "ARCH-1"}, content_type="application/json"
    )
    c.patch(f"/api/products/{sugar.id}/", {"is_active": False}, content_type="application/json")
    assert all(p["id"] != str(sugar.id) for p in c.get("/api/products/").json())
    assert c.get("/api/products/barcode/ARCH-1/").status_code == 404


def test_catalog_manage_permission(base):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    from backend.api.auth import set_pin

    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    c.post(
        "/api/auth/login/", {"username": "cashier", "pin": "1111"}, content_type="application/json"
    )
    assert (
        c.patch(
            f"/api/products/{base['sugar'].id}/", {"sale_price": 1}, content_type="application/json"
        ).status_code
        == 403
    )
    assert c.get(f"/api/products/{base['sugar'].id}/").status_code == 200
    assert "cost_milli" not in str(c.get(f"/api/products/{base['sugar'].id}/").json()["movements"])
