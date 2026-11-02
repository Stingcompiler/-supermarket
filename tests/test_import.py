"""3.4: استيراد CSV — المعاينة لا تكتب، الأخطاء والتكرارات بالسطر، التنفيذ للصالح فقط."""

import pytest
from django.test import Client

from backend.catalog.models import Barcode, Category, Product
from backend.inventory.models import StockBalance
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db

HEADER = (
    "sku,name_ar,unit,sale_price,is_weighed,barcode,category,opening_qty,opening_cost,reorder_level"
)
CSV = (
    HEADER
    + """
OIL1,زيت فول,عبوة,4250,0,6250000000011,زيوت,10,3800,2
LEN2,عدس,كجم,2400,1,,بقوليات,12.5,1900,3
BAD1,سعر كسري,عبوة,12.5,0,,,,,
=CMD,حقن صيغة,عبوة,100,0,,,,,
OIL1,مكرر في الملف,عبوة,100,0,,,,,
SUG1,موجود مسبقاً,عبوة,100,0,,,,,
DUPBC,باركود مكرر,عبوة,100,0,6250000000011,,,,
HALF,عبوة نصف,عبوة,100,0,,,1.5,10,
"""
)


def _client():
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    return c


def test_preview_classifies_and_writes_nothing(base):
    c = _client()
    before = Product.objects.count()
    r = c.post(
        "/api/import/products/preview/", {"csv": CSV}, content_type="application/json"
    ).json()
    status = {row["line"]: row["status"] for row in r["rows"]}
    assert status == {
        2: "valid",
        3: "valid",
        4: "error",
        5: "error",
        6: "duplicate",
        7: "duplicate",
        8: "duplicate",
        9: "error",
    }
    assert r["counts"] == {"valid": 2, "error": 3, "duplicate": 3}
    errors = {row["line"]: " ".join(row["errors"]) for row in r["rows"]}
    assert "رمز صيغة" in errors[5] and "السطر 2" in errors[6] and "عدد صحيح" in errors[4]
    assert Product.objects.count() == before


def test_commit_imports_only_valid_rows_with_opening_stock(base):
    c = _client()
    r = c.post(
        "/api/import/products/commit/",
        {"csv": CSV, "import_id": "imp-1"},
        content_type="application/json",
    )
    assert r.status_code == 201, r.json()
    assert sorted(r.json()["created"]) == ["LEN2", "OIL1"]
    assert r.json()["skipped_lines"] == [4, 5, 6, 7, 8, 9]
    oil = Product.objects.get(sku="OIL1")
    assert oil.sale_price == 4250 and oil.category.name_ar == "زيوت"
    assert Barcode.objects.get(code="6250000000011").product == oil
    bal = StockBalance.objects.get(product=oil)
    assert (bal.qty_milli, bal.avg_cost_milli) == (10_000, 3_800_000)
    assert StockBalance.objects.get(product__sku="LEN2").qty_milli == 12_500
    assert Category.objects.filter(name_ar="بقوليات").exists()
    assert not Product.objects.filter(sku__in=["BAD1", "=CMD", "HALF"]).exists()
    # إعادة نفس الملف: كل شيء مكرر الآن، لا يُستورد شيء
    r2 = c.post("/api/import/products/commit/", {"csv": CSV}, content_type="application/json")
    assert r2.status_code == 422


def test_missing_columns_and_permission(base):
    c = _client()
    r = c.post(
        "/api/import/products/preview/",
        {"csv": "sku,name_ar\nA,ب\n"},
        content_type="application/json",
    ).json()
    assert r["rows"] == [] and "أعمدة مطلوبة ناقصة" in r["general"][0]
    reports = Client()
    reports.get("/", {"boot": TEST_BOOT_SECRET})
    reports.post(
        "/api/auth/login/",
        {"username": "reports", "password": "pw-reports"},
        content_type="application/json",
    )
    assert (
        reports.post(
            "/api/import/products/preview/", {"csv": CSV}, content_type="application/json"
        ).status_code
        == 403
    )
