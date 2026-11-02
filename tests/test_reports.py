"""المرحلة 6: التقارير — أرقام صحيحة من مستندات حقيقية، الصلاحيات، وحماية CSV من حقن الصيغ."""

import csv
import io

import pytest
from django.test import Client

from backend.accounts.models import RoleCode, User
from backend.api.auth import set_pin
from backend.reports import base as RB
from backend.reports.definitions import REPORTS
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
def world(base):
    owner = base["users"]["owner"]
    sugar = base["sugar"]
    sugar.reorder_level_milli = 25_000
    sugar.save()
    # 30 عبوة بتكلفة 1,000 ج للوحدة (1,000,000 بالألف)
    posting.post_opening_stock(owner, sugar.id, 30_000, 1_000_000, "op")
    shift = posting.open_shift(owner, 1_000, "sh").document_id

    def sale(key, qty, payments, customer=None, discount=0):
        return posting.post_sale(
            owner,
            posting.SaleInput(
                shift_id=str(shift),
                lines=[posting.LineInput(str(sugar.id), qty)],
                payments=[posting.PaymentInput(**p) for p in payments],
                customer_id=str(customer) if customer else None,
                discount=discount,
            ),
            key,
        )

    s1 = sale("s1", 4_000, [{"method": "cash", "amount": 5_500}], discount=500)  # 6,000 − 500
    s2 = sale(
        "s2",
        2_000,
        [{"method": "credit", "amount": 3_000}],
        customer=base["customer"].id,
    )
    s3 = sale(
        "s3",
        1_000,
        [{"method": "bank", "amount": 1_500, "reference": "TX1"}],
        customer=base["customer"].id,
    )
    s4 = sale("s4", 1_000, [{"method": "cash", "amount": 1_500}])
    posting.reverse_sale(owner, s4.document_id, "خطأ إدخال", "rev4", shift_id=str(shift))
    posting.post_receipt(owner, base["customer"].id, 1_000, "cash", "rc1", shift_id=str(shift))
    posting.post_cash_out(owner, shift, "expense", 300, "كهرباء", "co1", category="كهرباء")
    return {**base, "shift": shift, "s1": s1, "s2": s2, "s3": s3}


def _run(code, show_cost=True, **q):
    report = REPORTS[code]
    return RB.execute(report, RB.parse_params(q, show_cost))


def test_sales_summary_separates_voided_returns_and_old_collections(world):
    r = _run("sales_summary")
    t = r["totals"]
    # الأصول: 5,500 + 3,000 + 1,500 + 1,500 ؛ الملغى −1,500 ؛ لا مرتجعات
    assert (t["invoices"], t["sales"], t["discount"], t["voided"], t["returns"]) == (
        4,
        11_500,
        500,
        -1_500,
        0,
    )
    assert t["net"] == 10_000
    assert t["gross"] == 12_000
    # تحصيل الدين القديم (1,000) لا يظهر في المبيعات
    assert all(row["sales"] != 12_500 for row in r["rows"])


def test_collections_split_by_method_pending_and_old_debt(world):
    t = _run("collections")["totals"]
    assert t["sales_cash"] == 5_500  # الفاتورة الملغاة لا تُحسب
    assert t["credit_sales"] == 3_000
    assert t["bank_pending"] == 1_500 and t["sales_bank"] == 0
    assert t["old_cash"] == 1_000 and t["old_bank"] == 0


def test_gross_profit_uses_historical_cost_and_hides_without_permission(world):
    t = _run("gross_profit")["totals"]
    # الإيراد 11,500 − ملغى؛ الفاتورة المعكوسة مستبعدة: 5,500+3,000+1,500 = 10,000
    # التكلفة: 7 عبوات × 1,000 = 7,000
    assert (t["revenue"], t["cost"], t["gross"]) == (10_000, 7_000, 3_000)
    r = _run("gross_profit")
    assert any("صافي ربح" in n for n in r["notes"])  # تنويه صريح بأنه ليس صافي ربح


def test_stock_reports_and_cost_columns_follow_permission(world):
    with_cost = _run("stock_balance", show_cost=True)
    row = next(r for r in with_cost["rows"] if r["sku"] == "SUG1")
    assert row["qty"] == 23_000 and row["value"] == 23_000 and row["low"]
    without = _run("stock_balance", show_cost=False)
    assert "value" not in {c["key"] for c in without["columns"]}
    assert all("value" not in r and "avg_cost" not in r for r in without["rows"])
    assert [r["sku"] for r in _run("low_stock")["rows"]] == ["SUG1"]
    moves = _run("stock_movements")["rows"]
    assert {m["kind"] for m in moves} >= {"بيع", "عكس بيع", "رصيد افتتاحي"}


def test_expenses_and_debts(world):
    e = _run("expenses")
    assert e["totals"]["amount"] == 300 and e["rows"][0]["category"] == "كهرباء"
    aging = _run("debt_aging")
    # 3,000 آجل + 1,500 تحويل معلّق (يبقى ديناً حتى يُؤكَّد) − 1,000 تحصيل
    assert aging["totals"]["total"] == 3_500
    assert _run("debts_due")["rows"] == []  # لم يستحق بعد


def test_every_report_runs_and_has_definition_in_reports_md(world):
    from pathlib import Path

    doc = (Path(__file__).resolve().parent.parent / "REPORTS.md").read_text(encoding="utf-8")
    for code in REPORTS:
        r = _run(code)
        assert {"columns", "rows", "totals", "notes"} <= set(r)
        assert f"`{code}`" in doc, f"REPORTS.md lacks {code}"
    assert "صافي ربح" in doc


@pytest.mark.parametrize(
    "value, expected",
    [
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+1+1", "'+1+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tcmd", "'\tcmd"),
        ("سكر", "سكر"),
        ("", ""),
    ],
)
def test_csv_formula_injection_neutralised(value, expected):
    assert RB.safe_cell(value) == expected


def test_csv_export_api_escapes_text_keeps_numbers_and_translates_headers(world):
    from backend.parties.models import Customer

    Customer.objects.filter(pk=world["customer"].pk).update(name="=cmd|' /C calc'!A0")
    c = _client("owner", password="pw-owner")
    resp = c.get("/api/reports/csv/debt_aging/")
    assert resp.status_code == 200 and resp["Content-Type"].startswith("text/csv")
    text = resp.content.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert rows[0][0] == "العميل"
    assert rows[1][0].startswith("'=")
    assert rows[1][-1] == "3500"  # رقم خالص
    c.patch("/api/auth/me/", {"language": "en"}, content_type="application/json")
    rows = list(csv.reader(io.StringIO(c.get("/api/reports/csv/debt_aging/").content.decode())))
    assert rows[0][0].lstrip("﻿") == "Customer"


def test_report_permissions(world):
    set_pin(world["users"]["cashier"], "1111")
    world["users"]["cashier"].save()
    cashier = _client("cashier", pin="1111")
    assert cashier.get("/api/reports/").json()["reports"] == []
    assert cashier.get("/api/reports/run/sales_summary/").status_code == 403
    reports_user = _client("reports", password="pw-reports")
    codes = {r["code"] for r in reports_user.get("/api/reports/").json()["reports"]}
    assert "sales_summary" in codes and "gross_profit" not in codes and "audit_log" not in codes
    assert reports_user.get("/api/reports/run/gross_profit/").status_code == 403
    r = reports_user.get("/api/reports/run/stock_balance/").json()
    assert "value" not in {c["key"] for c in r["columns"]}
    owner = _client("owner", password="pw-owner")
    assert owner.get("/api/reports/run/nope/").status_code == 404
    bad = owner.get("/api/reports/run/sales_summary/", {"from": "2026-12-01", "to": "2026-11-01"})
    assert bad.status_code == 422
    assert User.objects.filter(role_id=RoleCode.REPORTS).exists()
