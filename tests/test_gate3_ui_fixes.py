"""بنود بوابة 3 غير المحمية: مدخلات المرتجع المعطوبة 4xx (3-S3)، وإيصال المرتجع بوحدته (3-N5)."""

import datetime as dt
import uuid

import pytest

from backend.printing.receipt import render
from backend.printing.sale_receipt import return_receipt
from backend.sales.models import Sale, SalesReturn
from backend.services import posting as P
from tests.test_phase3_checklist import _client, _receive, _shift

pytestmark = pytest.mark.django_db

NOW = dt.datetime(2026, 11, 5, 10, 0, tzinfo=dt.UTC)


def _carton_sale(base):
    sugar, carton = base["sugar"], base["sugar_carton"]
    _receive(base, sugar, carton, 2_000, 12_000, "pur")
    shift = _shift(base)
    res = P.post_sale(
        base["users"]["owner"],
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[
                P.LineInput(
                    product_id=str(sugar.id), qty_milli=1_000, product_unit_id=str(carton.id)
                )
            ],
            payments=[P.PaymentInput(method="cash", amount=17_000)],
        ),
        "sale",
        now=NOW,
    )
    return Sale.objects.get(pk=res.document_id), shift


def _json(c, url, body):
    return c.post(url, body, content_type="application/json", headers={"Idempotency-Key": "k"})


def test_malformed_return_input_gets_4xx_not_500(base):
    sale, _shift_ = _carton_sale(base)
    line_id = str(sale.lines.get().id)
    c = _client()
    for url in (f"/api/sales/{sale.id}/return-quote/", f"/api/sales/{sale.id}/returns/"):
        for body in (
            {"lines": "x"},
            {"lines": {"a": 1}},
            {"lines": ["x"]},
            {"lines": [{"sale_line_id": "not-a-uuid", "qty_milli": 1000}]},
            {"lines": [{"sale_line_id": str(uuid.uuid4()), "qty_milli": 1000}]},
            {"lines": [{"sale_line_id": line_id, "qty_milli": "1000"}]},
            {"lines": [{"sale_line_id": line_id, "base_qty_milli": 1.5}]},
            [1, 2],
        ):
            r = _json(c, url, body)
            assert 400 <= r.status_code < 500, (url, body, r.status_code)
        r = _json(c, f"/api/sales/{uuid.uuid4()}/return-quote/", {"lines": []})
        assert r.status_code == 404
    assert not SalesReturn.objects.exists()
    # المدخل السليم ما زال يعمل
    r = _json(
        c,
        f"/api/sales/{sale.id}/return-quote/",
        {"lines": [{"sale_line_id": line_id, "base_qty_milli": 1000}]},
    )
    assert r.status_code == 200 and r.json()["total"] == 1_417


def test_return_receipt_prints_quantity_with_its_unit(base):
    sale, shift = _carton_sale(base)
    line = sale.lines.get()
    owner = base["users"]["owner"]
    pack = P.post_sales_return(
        owner,
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=[P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=1_000)],
            reason="عبوة تالفة",
            cash_refund=1_417,
            shift_id=str(shift.id),
        ),
        "r-pack",
        now=NOW,
    )
    data = return_receipt(SalesReturn.objects.get(pk=pack.document_id))
    assert data.lines[0].detail == "1 عبوة"
    assert data.lines[0].total == 1_417
    render(data, 80)  # يُرسم دون خطأ بسطر التفصيل الجديد
    # بقية الكرتونة (11 عبوة) ليست مضاعفاً للكرتونة: تُطبع بالعبوة
    rest = P.post_sales_return(
        owner,
        P.ReturnInput(
            sale_id=str(sale.id),
            lines=[P.ReturnLineInput(sale_line_id=str(line.id), base_qty_milli=11_000)],
            reason="الباقي",
            cash_refund=15_583,
            shift_id=str(shift.id),
        ),
        "r-rest",
        now=NOW,
    )
    data = return_receipt(SalesReturn.objects.get(pk=rest.document_id))
    assert data.lines[0].detail == "11 عبوة"
