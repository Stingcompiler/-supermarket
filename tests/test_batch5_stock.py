"""المرحلة 7، الدفعة 5: إعادة التسعير الجمعي لأصناف مختارة («مجموعة» في المواصفة) وعكسها."""

import pytest
from django.test import Client

from backend.catalog.models import Product
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _owner():
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content
    return c


def test_reprice_chosen_products_only_and_reverse(base):
    c = _owner()
    sugar, lentils = base["sugar"], base["lentils"]
    body = {"product_ids": [str(sugar.id)], "mode": "amount", "value": 100, "rounding": 0}
    prev = c.post("/api/reprice/preview/", body, content_type="application/json").json()
    # الصنف ووحدة الكرتونة كلاهما يُسعَّر؛ كل التغييرات للصنف المختار وحده
    assert prev["count"] == 2
    assert {ch["product_id"] for ch in prev["changes"]} == {str(sugar.id)}
    job = c.post("/api/reprice/jobs/", body, content_type="application/json")
    assert job.status_code == 201, job.json()
    assert Product.objects.get(pk=sugar.pk).sale_price == 1_600
    assert Product.objects.get(pk=lentils.pk).sale_price == 2_400  # خارج المجموعة
    jobs = c.get("/api/reprice/jobs/").json()
    assert jobs[0]["scope"]["product_ids"] == [str(sugar.id)] and jobs[0]["scope_label"] == "1"
    rev = c.post(
        f"/api/reprice/jobs/{job.json()['id']}/reverse/",
        {"reason": "خطأ"},
        content_type="application/json",
    )
    assert rev.status_code == 200, rev.json()
    assert Product.objects.get(pk=sugar.pk).sale_price == 1_500
