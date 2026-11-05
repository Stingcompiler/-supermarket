"""N-023 (إعادة المراجعة الخامسة لبوابة 3، 2026-11-05). كُتبت لتفشل قبل الإصلاح.

3-U1 (شق العرض) دفعة المورد النقدية تظهر في معاينة الوردية وطباعتها فيُفسَّر النقد المتوقع؛
3-U4 مسودة مرتجع الشراء تجمع البند المكرر وتعرض قيمة الاعتماد بعد اعتماد مسودة أخرى؛
3-U5 مدخلات معطوبة في مسارات المرحلة 3 ترد 4xx لا 500.
"""

import json
import uuid

import pytest
from django.test import Client

from backend.cash.models import Shift
from backend.parties.models import Supplier
from backend.printing.sale_receipt import shift_receipt
from backend.purchases.models import PurchaseReturn, SupplierPayment
from backend.services import posting as P
from tests.conftest import TEST_BOOT_SECRET
from tests.test_review_rr_fixes import _ok, _purchase

pytestmark = pytest.mark.django_db


def _client():
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    assert r.status_code == 200
    return c


def _send(c, method, url, body):
    headers = {"Idempotency-Key": uuid.uuid4().hex}
    return getattr(c, method)(
        url, json.dumps(body), content_type="application/json", headers=headers
    )


# ---------- 3-U1 (العرض): دفعة المورد النقدية في ملخص الوردية ----------


def _supplier_cash_payment(base, amount):
    owner = base["users"]["owner"]
    p = _purchase(base, [(base["sugar"], base["sugar_carton"], 1_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    shift = Shift.objects.get(pk=P.open_shift(owner, 500, "shf").document_id)
    pay = SupplierPayment.objects.create(
        supplier=p.supplier, amount=amount, method="cash", created_by=owner
    )
    P.post_supplier_payment(owner, pay.id, "pay", shift_id=shift.id)
    return shift


def test_shift_preview_shows_supplier_cash_payments(base):
    _supplier_cash_payment(base, 3_000)
    shift = _client().get("/api/shift/current/").json()["shift"]
    assert shift["supplier_payments"] == -3_000
    parts = ("opening_cash", "cash_sales", "collections_cash", "refunds", "expenses")
    explained = sum(shift[k] for k in parts) + shift["withdrawals"] + shift["supplier_payments"]
    assert explained == shift["expected_cash"] == -2_500  # كل حركة في الدرج لها سطر


def test_printed_shift_summary_has_a_supplier_payments_line(base):
    shift = _supplier_cash_payment(base, 3_000)
    P.close_shift(base["users"]["owner"], shift.id, 0, "cls", reason="الدرج فارغ")
    shift.refresh_from_db()
    data = shift_receipt(shift)
    labels = dict(data.totals)
    assert "دفعات موردين نقداً" in labels, labels
    assert "3,000" in labels["دفعات موردين نقداً"]


# ---------- 3-U4: مسودة مرتجع الشراء ----------


def test_purchase_return_draft_total_equals_the_posted_total(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 12_345)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    c = _client()
    good = {"purchase_id": str(p.id), "reason": "تالف"}
    line = {"purchase_line_id": str(pl.id), "qty_milli": 250}
    dup = _send(c, "post", "/api/purchase-returns/", {**good, "lines": [line, line]}).json()
    posted = _send(c, "post", f"/api/purchase-returns/{dup['id']}/post/", {}).json()
    assert dup["total"] == posted["result"]["total"] == 6_173  # البند المكرر يُسعَّر مجموعاً
    a = _send(c, "post", "/api/purchase-returns/", {**good, "lines": [line]}).json()
    b = _send(c, "post", "/api/purchase-returns/", {**good, "lines": [line]}).json()
    pa = _send(c, "post", f"/api/purchase-returns/{a['id']}/post/", {}).json()["result"]["total"]
    listed = {r["id"]: r["total"] for r in c.get(f"/api/purchases/{p.id}/returns/").json()}
    pb = _send(c, "post", f"/api/purchase-returns/{b['id']}/post/", {}).json()["result"]["total"]
    assert listed[b["id"]] == pb  # المسودة المتبقية تعرض ما سيُعتمد بعد اعتماد غيرها
    assert dup["total"] + pa + pb == 12_345
    _ok()


# ---------- 3-U5: مدخلات معطوبة → 4xx ----------


# معاملات حقيقية لكل طلب كما في التشغيل: داخل معاملة الاختبار الواحدة يُعلَّم رفض القاعدة لرقم
# ضخم «معاملة معطوبة» فتفشل الطلبات التالية، وهذا لا يحدث خارج الاختبار.
@pytest.mark.django_db(transaction=True)
def test_malformed_bodies_on_phase3_routes_are_4xx(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 3_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    sup = p.supplier
    c = _client()
    draft = _send(
        c,
        "post",
        "/api/purchases/",
        {
            "supplier_id": str(sup.id),
            "lines": [{"product_id": str(sugar.id), "qty_milli": 1000, "unit_cost": 5}],
        },
    ).json()
    count = _send(c, "post", "/api/inventory/counts/", {"all": True}).json()
    count_line = count["lines"][0]["id"]
    huge = 10**30
    cases = [
        ("post", "/api/suppliers/", [1, 2]),
        ("post", "/api/suppliers/", "s"),
        ("patch", f"/api/suppliers/{sup.id}/", 5),
        ("post", "/api/purchases/", [1, 2]),
        ("put", f"/api/purchases/{draft['id']}/", 5),
        ("put", f"/api/purchases/{draft['id']}/", {"invoice_date": "2026-11-01", "lines": [1]}),
        ("put", f"/api/purchases/{draft['id']}/", {"invoice_date": "2026-11-01", "lines": [None]}),
        (
            "put",
            f"/api/purchases/{draft['id']}/",
            {"lines": [{"product_id": str(sugar.id), "qty_milli": huge, "unit_cost": 5}]},
        ),
        (
            "put",
            f"/api/purchases/{draft['id']}/",
            {"lines": [{"product_id": str(sugar.id), "qty_milli": 1000, "unit_cost": huge}]},
        ),
        (
            "post",
            f"/api/suppliers/{sup.id}/payments/",
            {"amount": huge, "method": "bank", "reference": "r"},
        ),
        ("post", "/api/inventory/adjustments/", [1, 2]),
        (
            "post",
            "/api/inventory/adjustments/",
            {"reason": "damaged", "qty_milli": huge, "product_id": str(sugar.id)},
        ),
        ("post", f"/api/products/{sugar.id}/units/", "s"),
        (
            "post",
            f"/api/products/{sugar.id}/units/",
            {"unit_name": "ربطة", "factor_milli": huge, "sale_price": 9000},
        ),
        ("patch", f"/api/products/{sugar.id}/", 5),
        ("patch", f"/api/products/{sugar.id}/", {"sale_price": huge}),
        ("post", "/api/reprice/preview/", [1, 2]),
        (
            "post",
            "/api/reprice/jobs/",
            {"product_ids": 1.5, "mode": "percent", "value": 10, "rounding": 0},
        ),
        (
            "post",
            "/api/reprice/jobs/",
            {"product_ids": True, "mode": "percent", "value": 10, "rounding": 0},
        ),
        ("put", "/api/settings/store/", 5),
        ("post", "/api/opening-balances/", [1, 2]),
        (
            "post",
            "/api/opening-balances/",
            {"supplier_id": str(sup.id), "amount": huge, "as_of": "2026-01-01"},
        ),
        ("put", f"/api/inventory/counts/{count['id']}/", [1, 2]),
        ("put", f"/api/inventory/counts/{count['id']}/", {"lines": 1.5}),
        ("put", f"/api/inventory/counts/{count['id']}/", {"lines": [None]}),
        (
            "put",
            f"/api/inventory/counts/{count['id']}/",
            {"lines": [{"id": count_line, "counted_qty_milli": huge}]},
        ),
    ]
    for method, url, body in cases:
        r = _send(c, method, url, body)
        assert 400 <= r.status_code < 500, (method, url, body, r.status_code, r.content[:200])
        assert r.json().get("error"), (url, r.content[:200])
    # سبب ليس نصاً يُهمل كما يُهمل أي سبب غير معروف (السلوك القائم)، دون 500
    r = _send(
        c,
        "put",
        f"/api/inventory/counts/{count['id']}/",
        {"lines": [{"id": count_line, "reason": [1]}]},
    )
    assert r.status_code == 200, r.content
    assert next(ln for ln in r.json()["lines"] if ln["id"] == count_line)["reason"] != [1]
    r = c.get("/api/audit/?before=abc")
    assert r.status_code == 400, r.content
    # لا كتابة من أي طلب مرفوض، والمدخل السليم ما زال يعمل
    assert not PurchaseReturn.objects.exists()
    assert Supplier.objects.count() == 1
    ok = _send(c, "post", "/api/suppliers/", {"name": "مورد سليم"})
    assert ok.status_code == 201, ok.content
