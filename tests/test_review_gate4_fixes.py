"""إصلاحات مراجعة بوابة المرحلة 4 (2026-11-05). كُتبت لتفشل قبل الإصلاح (خطة المراجعة 6).

C1 منح الدور صلاحية غير قابلة للتفويض يُرفض في الطبقة لا في الواجهة؛ C3 سند التحصيل نقداً أو
تحويلاً فقط في النواة؛ C2 عكس فاتورة استهلكت رصيداً مقدماً يعيد الرصيد ولا يترك ديناً سالباً؛
M1 القيد المعكوس لا يظهر مفتوحاً أو متأخراً؛ L1 مدخلات تخصيص معطوبة ترجع 4xx لا 500.
"""

import datetime as dt
import uuid

import pytest

from backend.accounts.models import RolePermission
from backend.accounts.permissions import has_perm
from backend.core.management.commands.rebuild_balances import rebuild
from backend.ledger.aging import customer_aging
from backend.ledger.models import CustomerReceipt, ReceivableEntry
from backend.sales.models import Sale
from backend.services import posting as P
from backend.services.exceptions import IdempotencyConflict, InvalidDocument
from tests.test_review_gate3_fixes import NOW, _client, _shift

pytestmark = pytest.mark.django_db


def _ok():
    report = rebuild(apply=False)
    assert report["ok"], report


def _post(c, url, body, key="k"):
    return c.post(url, body, content_type="application/json", headers={"Idempotency-Key": key})


# ---------- C1: منح الدور صلاحية غير قابلة للتفويض ----------


@pytest.mark.parametrize(
    "code", ["debt.waive", "opening_balance.post", "backup.restore", "staff.manage"]
)
def test_role_grant_of_non_delegable_permission_is_refused_by_the_api(base, code):
    owner = _client("owner", password="pw-owner")
    for role in ("cashier", "manager"):
        r = owner.put(
            "/api/permissions/",
            {"role": role, "permission": code, "granted": True},
            content_type="application/json",
        )
        assert r.status_code == 422, (role, code, r.content)
        assert not RolePermission.objects.filter(role_id=role, permission_id=code).exists()
    assert not has_perm(base["users"]["cashier"], code)
    # سحب صلاحية افتراضية من دور يبقى مسموحاً
    r = owner.put(
        "/api/permissions/",
        {"role": "cashier", "permission": "sale.post", "granted": False},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content


# ---------- C3: وسيلة سند التحصيل في النواة ----------


@pytest.mark.parametrize("method", ["waiver", "credit", "credit_note"])
def test_collection_receipt_accepts_only_cash_or_bank_in_the_core(base, method):
    owner, customer = base["users"]["owner"], base["customer"]
    with pytest.raises(InvalidDocument):
        P.post_receipt(owner, customer.id, 1_000, method, f"rc-{method}", reference="x")
    assert not CustomerReceipt.objects.exists()


# ---------- C2: عكس فاتورة استهلكت رصيداً مقدماً ----------


def test_reverse_sale_releases_credit_consumed_by_use_credit(base):
    owner, customer, sugar = base["users"]["owner"], base["customer"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    P.post_receipt(
        owner, customer.id, 5_000, "cash", "rc", shift_id=str(shift.id)
    )  # لا دين: رصيد مقدم
    customer.refresh_from_db()
    assert (customer.receivable_balance, customer.credit_balance) == (0, 5_000)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=2_000)],
            payments=[P.PaymentInput(method="credit", amount=3_000)],
            customer_id=str(customer.id),
            use_credit=True,
        ),
        "sale",
        now=NOW,
    )
    assert sale.result["credit_used"] == 3_000
    customer.refresh_from_db()
    assert (customer.receivable_balance, customer.credit_balance) == (0, 2_000)
    P.reverse_sale(owner, sale.document_id, "غلط", "rev", shift_id=str(shift.id), now=NOW)
    customer.refresh_from_db()
    assert (customer.receivable_balance, customer.credit_balance) == (0, 5_000)
    total_remaining = sum(e.remaining for e in ReceivableEntry.objects.filter(customer=customer))
    assert total_remaining == customer.receivable_balance == 0
    assert customer_aging(customer_id=customer.id)["totals"]["total"] == 0
    applied = CustomerReceipt.objects.filter(kind="credit_applied", reversal_of__isnull=True).get()
    assert applied.status == "reversed"
    # الرصيد كله متاح لفاتورة تالية
    sale2 = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=3_000)],
            payments=[P.PaymentInput(method="credit", amount=4_500)],
            customer_id=str(customer.id),
            use_credit=True,
        ),
        "sale2",
        now=NOW,
    )
    assert sale2.result["credit_used"] == 4_500
    customer.refresh_from_db()
    assert (customer.receivable_balance, customer.credit_balance) == (0, 500)
    _ok()


# ---------- L1: مدخلات تخصيص معطوبة ----------


def test_receipt_with_malformed_allocations_returns_4xx(base):
    owner = _client("owner", password="pw-owner")
    url = f"/api/customers/{base['customer'].id}/receipts/"
    for i, allocs in enumerate(
        [
            [{"amount": "50"}],
            [{"entry_id": str(uuid.uuid4()), "amount": 12.7}],
            [{"entry_id": "not-a-uuid", "amount": 50}],
            [{"entry_id": str(uuid.uuid4()), "amount": 50}],
        ]
    ):
        r = _post(owner, url, {"amount": 100, "method": "cash", "allocations": allocs}, f"m-{i}")
        assert 400 <= r.status_code < 500, (allocs, r.status_code, r.content[:200])
    assert not CustomerReceipt.objects.exists()
    assert Sale.objects.count() == 0


# ---------- L2: ملاحظة الرصيد الافتتاحي ضمن حمولة التكرار ----------


def test_opening_balance_same_key_with_different_note_conflicts(base):
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_balance(
        owner, "ob-1", customer_id=customer.id, amount=1_000, as_of=dt.date(2026, 9, 1), note="أ"
    )
    with pytest.raises(IdempotencyConflict):
        P.post_opening_balance(
            owner,
            "ob-1",
            customer_id=customer.id,
            amount=1_000,
            as_of=dt.date(2026, 9, 1),
            note="ب",
        )
    assert ReceivableEntry.objects.count() == 1


# ---------- M1: القيد المعكوس ليس مفتوحاً ولا متأخراً ----------


def test_reversed_sale_entry_is_not_open_or_overdue_in_views(base):
    owner, customer, sugar = base["users"]["owner"], base["customer"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 10_000, 1_000_000, "op")
    shift = _shift(base)
    sale = P.post_sale(
        owner,
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(sugar.id), qty_milli=2_000)],
            payments=[P.PaymentInput(method="credit", amount=3_000)],
            customer_id=str(customer.id),
        ),
        "sale",
        now=NOW,
    )
    ReceivableEntry.objects.filter(source_id=sale.document_id).update(due_date=dt.date(2020, 1, 1))
    P.reverse_sale(owner, sale.document_id, "غلط", "rev", shift_id=str(shift.id), now=NOW)
    c = _client("owner", password="pw-owner")
    card = c.get(f"/api/customers/{customer.id}/").json()
    assert card["receivable"] == 0 and card["overdue"] == 0
    statement = c.get(f"/api/customers/{customer.id}/statement/").json()
    assert statement["open_entries"] == []
    listing = c.get("/api/customers/?filter=overdue").json()
    rows = (
        listing
        if isinstance(listing, list)
        else listing.get("results") or listing.get("customers") or []
    )
    assert all(x["id"] != str(customer.id) for x in rows)
    assert listing.get("overdue_count", 0) == 0
    overdue = c.get("/api/dashboard/").json()["overdue"]
    assert not any(v for v in overdue.values() if isinstance(v, (int, float)))
