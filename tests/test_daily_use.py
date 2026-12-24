"""D-164: حفظ السلة، توحيد الهمزات في البحث، صفحات الأصناف، وتعديل المورد."""

import uuid

import pytest

from backend.catalog.models import Category, Product
from backend.core.models import AuditEvent
from backend.core.textnorm import normalize
from backend.parties.models import Customer, Supplier
from backend.sales.models import PosDraft, Sale
from backend.services import posting
from tests.test_api import _client, _login, _post, staff  # noqa: F401

pytestmark = pytest.mark.django_db
JSON = {"content_type": "application/json"}


@pytest.fixture
def owner(staff):  # noqa: F811
    c = _client()
    _login(c, "owner", password="pw-owner")
    return c


def _cart(product, cart_id="c1", qty=2_000, **extra):
    return {"id": cart_id, "lines": [{"product_id": str(product.id), "qty_milli": qty}], **extra}


# ---------- السلة المحفوظة ----------


def test_cart_and_held_invoices_survive_a_restart(owner, staff):  # noqa: F811
    sugar, customer = staff["sugar"], staff["customer"]
    body = {
        "cart": _cart(sugar, customer_id=str(customer.id), discount="50"),
        "held": [_cart(sugar, "h1", 1_000, at="2026-12-24T10:00:00Z")],
    }
    assert owner.put("/api/pos/draft/", body, **JSON).status_code == 200
    Product.objects.filter(pk=sugar.pk).update(sale_price=9_999)
    d = owner.get("/api/pos/draft/").json()
    line = d["cart"]["lines"][0]
    assert line["qty_milli"] == 2_000 and line["product"]["sale_price"] == 9_999  # السعر الحالي
    assert d["cart"]["customer"]["id"] == str(customer.id) and d["cart"]["discount"] == "50"
    assert [h["id"] for h in d["held"]] == ["h1"] and d["dropped_lines"] == 0
    assert not Sale.objects.exists()


def test_a_cart_that_was_sold_is_never_restored(owner, staff):  # noqa: F811
    sugar = staff["sugar"]
    posting.post_opening_stock(staff["users"]["owner"], sugar.id, 5_000, 1_000_000, "stock")
    _post(owner, "/api/shift/open/", {"opening_cash": 0}, key="open")
    owner.put("/api/pos/draft/", {"cart": _cart(sugar, qty=1_000), "held": []}, **JSON)
    sale = {
        "lines": [{"product_id": str(sugar.id), "qty_milli": 1_000}],
        "payments": [{"method": "cash", "amount": sugar.sale_price - 1}],
        "cart_id": "c1",
    }
    assert _post(owner, "/api/sales/", sale, key="bad").status_code == 422
    assert owner.get("/api/pos/draft/").json()["cart"] is not None  # لم تُبع بعد
    sale["payments"][0]["amount"] += 1
    r = _post(owner, "/api/sales/", sale, key="good")
    assert r.status_code == 201
    # انقطعت الكهرباء هنا: الشاشة لم تمسح السلة
    d = owner.get("/api/pos/draft/").json()
    assert d["cart"] is None and d["completed_sale"] == r.json()["sale"]["number"]
    owner.put("/api/pos/draft/", {"cart": _cart(sugar, "c2"), "held": []}, **JSON)
    assert owner.get("/api/pos/draft/").json()["cart"]["id"] == "c2"


def test_draft_drops_unavailable_products_and_rejects_garbage(owner, staff):  # noqa: F811
    sugar = staff["sugar"]
    owner.put("/api/pos/draft/", {"cart": _cart(sugar), "held": []}, **JSON)
    Product.objects.filter(pk=sugar.pk).update(is_active=False)
    d = owner.get("/api/pos/draft/").json()
    assert d["cart"] is None and d["dropped_lines"] == 1
    for bad in ({"cart": {"id": "x", "lines": []}}, {"cart": _cart(sugar, qty=-1)}, {"held": "no"}):
        assert owner.put("/api/pos/draft/", bad, **JSON).status_code == 400
    assert PosDraft.objects.count() == 1
    assert _client().get("/api/pos/draft/").status_code in (401, 403)


# ---------- البحث ----------


def test_search_ignores_hamza_taa_marbuta_and_diacritics(owner, staff):  # noqa: F811
    unit = staff["sugar"].base_unit
    Product.objects.create(sku="R1", name_ar="أرُزّ بسمتي", base_unit=unit, sale_price=10)
    Product.objects.create(sku="R2", name_ar="قهوة ١٠٠ جم", base_unit=unit, sale_price=10)
    Customer.objects.create(name="إيمان مصطفى")
    Supplier.objects.create(name="مؤسسة الأمل")

    def names(url, key="name_ar"):
        rows = owner.get(url).json()
        return [r[key] for r in (rows["results"] if isinstance(rows, dict) else rows)]

    assert names("/api/products/?q=ارز") == ["أرُزّ بسمتي"]
    assert names("/api/products/?q=قهوه 100") == ["قهوة ١٠٠ جم"]
    assert names("/api/customers/?q=ايمان مصطفي", "name") == ["إيمان مصطفى"]
    assert names("/api/suppliers/?q=موسسه الامل", "name") == ["مؤسسة الأمل"]
    assert normalize(" آلة ") == normalize("الة")


# ---------- صفحات الأصناف ----------


def test_products_page_by_page_and_by_category(owner, staff):  # noqa: F811
    unit, cat = staff["sugar"].base_unit, Category.objects.create(name_ar="بهارات")
    Product.objects.bulk_create(
        Product(sku=f"P{i}", name_ar="اسم مكرر", base_unit=unit, sale_price=1, category=cat)
        for i in range(130)
    )
    url = f"/api/products/?category={cat.id}"
    pages = [owner.get(f"{url}&offset={n}").json() for n in (0, 60, 120)]
    assert [len(p) for p in pages] == [60, 60, 10]
    assert len({r["id"] for p in pages for r in p}) == 130  # لا تكرار ولا فقد
    uncategorised = owner.get("/api/products/?category=none").json()
    assert uncategorised and all(p["category_id"] is None for p in uncategorised)
    assert owner.get("/api/products/?category=xyz").status_code == 422
    assert owner.get(f"/api/products/?category={uuid.uuid4()}").json() == []
    assert len(owner.get("/api/products/?offset=abc").json()) == 60


# ---------- المورد والصنف في سجل العمليات ----------


def test_supplier_edit_is_validated_and_audited(owner):
    s = Supplier.objects.create(name="النيل", phone="1")
    Supplier.objects.filter(pk=s.pk).update(payable_balance=700)
    url = f"/api/suppliers/{s.id}/"
    assert owner.patch(url, {"name": "  "}, **JSON).status_code == 422
    assert owner.patch(url, {"is_archived": "false"}, **JSON).status_code == 422
    r = owner.patch(url, {"name": "النيل الأزرق", "phone": "1"}, **JSON)
    assert r.status_code == 200 and r.json()["name"] == "النيل الأزرق"
    event = AuditEvent.objects.get(action="supplier.update")
    assert event.payload == {"name": "النيل الأزرق", "name_before": "النيل"}
    owner.patch(url, {"phone": "1"}, **JSON)
    assert AuditEvent.objects.filter(action="supplier.update").count() == 1
    s.refresh_from_db()
    assert s.payable_balance == 700


def test_creating_a_product_without_stock_is_audited(owner):
    body = {
        "name_ar": "ملح",
        "sku": "SALT",
        "unit_name": "كيس",
        "sale_price": 300,
        "opening_qty_milli": 0,
        "opening_cost_milli": 0,
    }
    assert _post(owner, "/api/products/", body, key="p").status_code == 201
    assert AuditEvent.objects.get(action="catalog.product.create").payload["code"] == "SALT"
