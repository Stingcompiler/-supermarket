"""المرحلة 7، الدفعة 7: المطبوعات — ملخص الوردية، والمدفوع والمتبقي في إيصال البيع."""

import pytest
from django.test import Client

from backend.api.auth import set_pin
from backend.cash.models import Shift
from backend.printing import receipt as R
from backend.printing.sale_receipt import sale_receipt, shift_receipt
from backend.sales.models import Sale
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


@pytest.fixture
def day(base):
    owner = base["users"]["owner"]
    posting.post_opening_stock(owner, base["sugar"].id, 20_000, 1_000_000, "op")
    shift_id = posting.open_shift(owner, 1_000, "sh").document_id

    def sale(key, payments, customer=True):
        return posting.post_sale(
            owner,
            posting.SaleInput(
                shift_id=str(shift_id),
                lines=[posting.LineInput(str(base["sugar"].id), 2_000)],
                payments=[posting.PaymentInput(**p) for p in payments],
                customer_id=str(base["customer"].id) if customer else None,
            ),
            key,
        )

    cash = sale("s1", [{"method": "cash", "amount": 3_000}], customer=False)
    mixed = sale("s2", [{"method": "cash", "amount": 1_000}, {"method": "credit", "amount": 2_000}])
    bank = sale("s3", [{"method": "bank", "amount": 3_000, "reference": "TX"}])
    return {**base, "shift_id": shift_id, "cash": cash, "mixed": mixed, "bank": bank}


def _labels(data):
    return [label for label, _ in data.totals]


def test_sale_receipt_states_paid_and_remaining_only_when_not_fully_paid(day):
    full = sale_receipt(Sale.objects.get(pk=day["cash"].document_id))
    assert "المتبقي على الحساب" not in _labels(full)
    mixed = dict(sale_receipt(Sale.objects.get(pk=day["mixed"].document_id)).totals)
    assert (mixed["المدفوع"], mixed["المتبقي على الحساب"]) == ("1,000", "2,000")
    pending = dict(sale_receipt(Sale.objects.get(pk=day["bank"].document_id)).totals)
    assert pending["تحويل بانتظار التأكيد"] == "3,000" and pending["المدفوع"] == "0"


def test_rejected_transfer_never_prints_as_paid(day):
    pay = Sale.objects.get(pk=day["bank"].document_id).payments.get()
    posting.confirm_bank_transfer(day["users"]["owner"], pay.id, "rejected", "rej")
    data = dict(sale_receipt(Sale.objects.get(pk=day["bank"].document_id)).totals)
    assert "تحويل بنكك" not in data and data["تحويل مرفوض"] == "3,000"
    assert data["المدفوع"] == "0"


def test_shift_summary_receipt_has_drawer_and_outside_drawer_sections(day):
    posting.close_shift(day["users"]["owner"], day["shift_id"], 4_900, "cl", reason="نقص فكة")
    shift = Shift.objects.select_related("close").get(pk=day["shift_id"])
    data = shift_receipt(shift)
    labels = _labels(data)
    assert data.total is None and data.title == "ملخص وردية"
    assert labels.index("النقد المتوقع") < labels.index("خارج الدرج — لا يُعدّ")
    assert labels.index("خارج الدرج — لا يُعدّ") < labels.index("مبيعات آجلة")
    totals = dict(data.totals)
    assert totals["النقد المتوقع"] == "5,000" and totals["المعدود"] == "4,900"
    assert totals["عجز"] == "-100"
    assert totals["مبيعات آجلة"] == "2,000" and totals["بنكك معلّق"] == "3,000"
    assert any("نقص فكة" in f for f in data.footer_lines)
    assert labels[0] == "فُتحت"  # التاريخ سطر تسمية/قيمة لا نص موسَّط
    for paper in (58, 80):
        for lang in ("ar", "en"):
            from dataclasses import replace

            img = R.render(replace(data, lang=lang), paper)
            assert img.width == R.PAPER_WIDTHS[paper] and img.mode == "1"


def test_shift_print_api(day, tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_PRINT_FILE_DIR", str(tmp_path))
    set_pin(day["users"]["cashier"], "1111")
    day["users"]["cashier"].save()
    c = _client("cashier", pin="1111")
    url = f"/api/shift/{day['shift_id']}/print/"
    assert (
        c.post(url, {"printer_id": f"file:{tmp_path}"}, content_type="application/json").status_code
        == 422
    )
    posting.close_shift(day["users"]["owner"], day["shift_id"], 5_000, "cl")
    r = c.post(
        url, {"printer_id": f"file:{tmp_path}", "paper_mm": 80}, content_type="application/json"
    )
    assert r.status_code == 200 and r.json()["ok"], r.json()
    assert any(tmp_path.iterdir())
