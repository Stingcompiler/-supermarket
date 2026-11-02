"""N-010 (Fable): الخصم ضمن حد الدور؛ فوقه PIN مشرف ويُسجَّل من أجاز (أمر العمل 6.3)."""

import pytest
from django.test import Client

from backend.accounts.models import Role
from backend.accounts.permissions import discount_limit_permille
from backend.api.auth import set_pin
from backend.core.models import AuditEvent
from backend.services import exceptions as E
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(base):
    owner = base["users"]["owner"]
    posting.post_opening_stock(owner, base["sugar"].id, 100_000, 1_000_000, "op")
    shift = posting.open_shift(owner, 0, "sh").document_id
    return {**base, "shift": str(shift)}


def _sale(actor, world, key, *, line_discount=0, invoice_discount=0, approver=None, qty=10_000):
    gross = qty // 1000 * 1_500
    total = gross - line_discount - invoice_discount
    return posting.post_sale(
        actor,
        posting.SaleInput(
            shift_id=world["shift"],
            lines=[posting.LineInput(str(world["sugar"].id), qty, discount=line_discount)],
            payments=[posting.PaymentInput("cash", total)],
            discount=invoice_discount,
            approved_by_id=str(approver.id) if approver else None,
        ),
        key,
    )


def test_defaults_and_owner_override(base):
    assert discount_limit_permille("owner") == 1000
    assert discount_limit_permille("manager") == 150
    assert discount_limit_permille("cashier") == 50
    assert discount_limit_permille("stock") == 0
    Role.objects.filter(pk="cashier").update(discount_limit_permille=100)
    assert discount_limit_permille("cashier") == 100
    Role.objects.filter(pk="owner").update(discount_limit_permille=10)
    assert discount_limit_permille("owner") == 1000  # المالك بلا حد دائماً


def test_cashier_within_limit_passes_and_is_recorded(world):
    cashier = world["users"]["cashier"]
    # 15,000 قبل الخصم؛ 5٪ = 750
    res = _sale(cashier, world, "ok", line_discount=500, invoice_discount=250)
    assert res.result["discount_total"] == 750
    assert res.result["discount_permille"] == 50
    assert "discount_approved_by" not in res.result


def test_cashier_over_limit_needs_supervisor_and_records_approver(world):
    cashier, manager, owner = (world["users"][k] for k in ("cashier", "manager", "owner"))
    with pytest.raises(E.DiscountLimitExceeded) as info:
        _sale(cashier, world, "over1", invoice_discount=751)
    assert info.value.code == "discount_over_limit"
    assert info.value.extra["discount_limit_permille"] == 50
    # معتمد بلا صلاحية (كاشير آخر) لا يكفي
    other = world["users"]["reports"]
    with pytest.raises(E.DiscountLimitExceeded):
        _sale(cashier, world, "over2", invoice_discount=751, approver=other)
    res = _sale(cashier, world, "over3", invoice_discount=751, approver=manager)
    assert res.result["discount_approved_by"] == str(manager.id)
    ev = AuditEvent.objects.get(action="sale.post", target_id=res.document_id)
    assert ev.payload["discount_approved_by"] == str(manager.id)
    # المدير فوق حده (15٪) يعتمد لنفسه لأنه يملك الصلاحية، ويُسجَّل
    res2 = _sale(manager, world, "mgr", invoice_discount=3_000)
    assert res2.result["discount_approved_by"] == str(manager.id)
    # المالك بلا حد ولا يُسجَّل معتمداً
    res3 = _sale(owner, world, "own", invoice_discount=14_000)
    assert "discount_approved_by" not in res3.result


def test_replay_same_key_returns_same_sale(world):
    cashier, manager = world["users"]["cashier"], world["users"]["manager"]
    a = _sale(cashier, world, "rep", invoice_discount=751, approver=manager)
    b = _sale(cashier, world, "rep", invoice_discount=751, approver=manager)
    assert a.document_id == b.document_id and b.replayed


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def test_gate_api_rejects_or_records_approval(world):
    for u, pin in (("cashier", "1111"), ("manager", "2222")):
        set_pin(world["users"][u], pin)
        world["users"][u].save()
    c = _client("cashier", pin="1111")
    body = {
        "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 10_000}],
        "payments": [{"method": "cash", "amount": 14_000}],
        "discount": 1_000,
    }
    r = c.post(
        "/api/sales/", body, content_type="application/json", headers={"Idempotency-Key": "d1"}
    )
    assert r.status_code == 422 and r.json()["error"] == "discount_over_limit"
    assert r.json()["discount_limit_permille"] == 50
    bad = {**body, "supervisor": {"username": "manager", "pin": "0000", "reason": "x"}}
    assert (
        c.post(
            "/api/sales/", bad, content_type="application/json", headers={"Idempotency-Key": "d2"}
        ).status_code
        == 403
    )
    ok = {
        **body,
        "supervisor": {"username": "manager", "pin": "2222", "reason": "عرض نهاية الأسبوع"},
    }
    r = c.post(
        "/api/sales/", ok, content_type="application/json", headers={"Idempotency-Key": "d3"}
    )
    assert r.status_code == 201, r.json()
    assert r.json()["result"]["discount_approved_by"] == str(world["users"]["manager"].id)
    assert AuditEvent.objects.filter(action="sale.supervisor_approval").exists()
    # حدود الأدوار: المالك يعدّل، المدير يقرأ فقط
    owner = _client("owner", password="pw-owner")
    manager = _client("manager", pin="2222")
    assert manager.get("/api/roles/discount-limits/").status_code == 200
    put = manager.put(
        "/api/roles/discount-limits/",
        {"role": "cashier", "limit_permille": 100},
        content_type="application/json",
    )
    assert put.status_code == 403
    put = owner.put(
        "/api/roles/discount-limits/",
        {"role": "cashier", "limit_permille": 100},
        content_type="application/json",
    )
    assert put.status_code == 200
    assert next(r for r in put.json()["roles"] if r["code"] == "cashier")["limit_permille"] == 100
    for bad_body in (
        {"role": "owner", "limit_permille": 5},
        {"role": "cashier", "limit_permille": 1001},
        {"role": "cashier", "limit_permille": True},
    ):
        assert (
            owner.put(
                "/api/roles/discount-limits/", bad_body, content_type="application/json"
            ).status_code
            == 422
        )
    r = c.post(
        "/api/sales/", body, content_type="application/json", headers={"Idempotency-Key": "d4"}
    )
    assert r.status_code == 201  # 1,000/15,000 = 6.6٪ ضمن الحد الجديد 10٪


def test_restore_refuses_corrupt_safety_copy(tmp_path, monkeypatch):
    """N-009: الإرجاع يتحقق من اللقطة قبل استبدال القاعدة ولا يمسها إن كانت معطوبة."""
    import sqlite3

    from backend.backup.errors import CorruptArchiveError
    from backend.core import upgrade

    db = tmp_path / "store.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    before = db.read_bytes()
    bad = tmp_path / "safety.db"
    bad.write_bytes(b"not a database at all" * 50)
    with pytest.raises(CorruptArchiveError):
        upgrade._restore(bad, db)
    assert db.read_bytes() == before
