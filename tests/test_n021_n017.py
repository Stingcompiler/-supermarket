"""N-021 وبنود N-017 غير القرارية (2026-11-05). كُتبت لتفشل قبل الإصلاح، عدا ما يُذكر أنه حارس.

3-T1 الرصيد الافتتاحي للمورد لا يظهر في سجل العمليات لمن لا يملك `cost.view`؛ 3-T4 مسودة مرتجع
الشراء بمدخلات معطوبة 4xx؛ `allow_other_store` و`muted` قيم منطقية صريحة لا «أي نص»؛ N-017 (2)
إعادة سند التحصيل 200 لا 201؛ N-017 (3) التعارض 409 لكل أوامر المرحلة 4 نواةً وعبر HTTP.
"""

import datetime as dt
import types
import uuid

import pytest

from backend.alerts.models import SoundSetting
from backend.backup import archive, crypto
from backend.cash.models import Shift
from backend.ledger.models import CustomerReceipt
from backend.purchases.models import PurchaseReturn
from backend.sales.models import Sale, SalePayment
from backend.services import posting as P
from backend.services.exceptions import IdempotencyConflict
from tests.test_backup import PHRASE, live_db  # noqa: F401 (fixture)
from tests.test_review_gate3_fixes import NOW, _client, _purchase
from tests.test_review_gate4_rereview import _consistent, _credit_sale

pytestmark = pytest.mark.django_db


def _do(c, method, url, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(c, method)(url, body, content_type="application/json", headers=headers)


def _other_store_backup(base, live_db, dest):
    """نسخة لمتجر آخر (معرّف مختلف) بالملح نفسه حتى تُفك بالعبارة."""
    other = types.SimpleNamespace(
        id=uuid.uuid4(), name="متجر آخر", kdf_salt=bytes(base["store"].kdf_salt)
    )
    return archive.create_backup(
        dest,
        crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt)),
        store=other,
        trigger="manual",
        actor=base["users"]["owner"],
        db_path=live_db / "store.db",
        settings_path=live_db / "settings.json",
        media_dir=live_db / "media",
    )


# ---------- 3-T1: الرصيد الافتتاحي للمورد في سجل العمليات ----------


def test_supplier_opening_balance_is_hidden_from_users_without_cost_view(base):
    from backend.parties.models import Supplier

    owner = base["users"]["owner"]
    supplier = Supplier.objects.create(name="مورد الافتتاح")
    P.post_opening_balance(
        owner, "ob-s", supplier_id=supplier.id, amount=987_654, as_of=dt.date(2026, 1, 1)
    )
    P.post_opening_balance(
        owner, "ob-c", customer_id=base["customer"].id, amount=4_321, as_of=dt.date(2026, 1, 1)
    )
    manager = _client("manager", password="pw-manager")
    rows = [r for r in manager.get("/api/audit/?action=opening_balance").json()["results"]]
    assert len(rows) == 2
    text = str([r["payload"] for r in rows])
    assert "987654" not in text  # مستحق المورد مخفي
    supplier_row = next(r for r in rows if r["cost_hidden"])
    assert (
        "amount" not in supplier_row["payload"] and "balance_after" not in supplier_row["payload"]
    )
    customer_row = next(r for r in rows if not r["cost_hidden"])
    assert customer_row["payload"]["amount"] == 4_321  # ديون العملاء ظاهرة للمدير كما في التقارير
    full = _client("owner", password="pw-owner").get("/api/audit/?action=opening_balance").json()
    assert "987654" in str([r["payload"] for r in full["results"]])  # المالك يرى الكل


# ---------- 3-T4: مسودة مرتجع الشراء بمدخلات معطوبة ----------


def test_malformed_purchase_return_draft_input_is_4xx(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 2_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    c = _client("owner", password="pw-owner")
    good = {"purchase_id": str(p.id), "reason": "تالف"}
    for body in (
        {**good, "lines": "x"},
        {**good, "lines": [1]},
        {**good, "lines": {"a": 1}},
        {**good, "lines": [None]},
        [1, 2],
        {**good, "purchase_id": "not-a-uuid", "lines": []},
        {**good, "purchase_id": str(uuid.uuid4()), "lines": []},
    ):
        r = _do(c, "post", "/api/purchase-returns/", body)
        assert 400 <= r.status_code < 500, (body, r.status_code, r.content)
    assert not PurchaseReturn.objects.exists()
    line = p.lines.get()
    r = _do(
        c,
        "post",
        "/api/purchase-returns/",
        {**good, "lines": [{"purchase_line_id": str(line.id), "qty_milli": 1_000}]},
    )
    assert r.status_code == 201, r.content  # المدخل السليم ما زال يعمل


# ---------- القيم المنطقية: allow_other_store و muted ----------


@pytest.mark.parametrize("flag", ["false", "0", "", "no", 0, None])
def test_allow_other_store_needs_an_explicit_true(base, live_db, tmp_path, flag):
    art = _other_store_backup(base, live_db, tmp_path / "usb")
    c = _client("owner", password="pw-owner")
    r = _do(
        c,
        "post",
        "/api/restore/",
        {"path": art.path, "phrase": PHRASE, "allow_other_store": flag},
    )
    assert r.status_code == 409 and r.json()["error"] == "other_store", (flag, r.content)


@pytest.mark.parametrize("flag", [True, "true", "1"])
def test_allow_other_store_true_passes_the_store_check(base, live_db, tmp_path, flag):
    art = _other_store_backup(base, live_db, tmp_path / "usb")
    c = _client("owner", password="pw-owner")
    # بلا تأكيد الاسم: يتجاوز فحص المتجر ويقف عند التأكيد، فلا استعادة تحدث
    r = _do(c, "post", "/api/restore/", {"path": art.path, "allow_other_store": flag})
    assert r.status_code == 422 and r.json()["error"] == "confirm_mismatch", (flag, r.content)


@pytest.mark.parametrize("flag", ["false", "0", "", 1, None, [], "true"])
def test_muted_must_be_a_boolean(base, flag):
    c = _client("owner", password="pw-owner")
    r = _do(c, "put", "/api/sounds/levels/follow_up/", {"muted": flag})
    assert r.status_code == 422, (flag, r.content)
    setting = SoundSetting.objects.filter(level="follow_up").first()
    assert setting is None or not setting.muted  # «false» نصاً لم يعد يكتم
    assert _do(c, "put", "/api/sounds/levels/follow_up/", {"muted": True}).status_code == 200
    assert _do(c, "put", "/api/sounds/levels/follow_up/", {"muted": False}).status_code == 200


# ---------- N-017 (2): إعادة سند التحصيل 200 ----------


def test_receipt_replay_returns_200_and_first_post_201(base):
    c = _client("owner", password="pw-owner")
    url = f"/api/customers/{base['customer'].id}/receipts/"
    body = {"amount": 500, "method": "bank", "reference": "TX"}
    first = _do(c, "post", url, body, key="rc-1")
    assert first.status_code == 201 and first.json()["replayed"] is False
    again = _do(c, "post", url, body, key="rc-1")
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["id"] == first.json()["id"]
    assert CustomerReceipt.objects.filter(kind="collection").count() == 1


# ---------- N-017 (3): 409 لأوامر المرحلة 4 ----------


def _bank_sale(base, shift, key):
    return P.post_sale(
        base["users"]["owner"],
        P.SaleInput(
            shift_id=str(shift.id),
            lines=[P.LineInput(product_id=str(base["sugar"].id), qty_milli=2_000)],
            payments=[P.PaymentInput(method="bank", amount=3_000, reference="BK")],
            customer_id=str(base["customer"].id),
        ),
        key,
        now=NOW,
    )


def test_every_phase4_command_conflicts_on_payload_change_and_replays_on_same(base):
    """حارس (السلوك صحيح بالمجسات، والاختبار كان غائباً): 13 أمراً."""
    owner, customer, sugar = base["users"]["owner"], base["customer"], base["sugar"]
    P.post_opening_stock(owner, sugar.id, 100_000, 1_000_000, "op")
    done = []

    r = P.open_shift(owner, 1_000, "k-open", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.open_shift(owner, 1_001, "k-open", now=NOW)
    assert P.open_shift(owner, 1_000, "k-open", now=NOW).replayed
    shift = Shift.objects.get(pk=r.document_id)
    done.append("open_shift")

    s = _credit_sale(base, shift, 2_000, 3_000, "k-sale")
    with pytest.raises(IdempotencyConflict):
        _credit_sale(base, shift, 1_000, 1_500, "k-sale")
    assert _credit_sale(base, shift, 2_000, 3_000, "k-sale").replayed
    done.append("post_sale")

    rc = P.post_receipt(owner, customer.id, 1_000, "cash", "k-rc", shift_id=str(shift.id), now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.post_receipt(
            owner, customer.id, 1_000, "cash", "k-rc", shift_id=str(shift.id), received_by="x"
        )
    with pytest.raises(IdempotencyConflict):
        P.post_receipt(owner, customer.id, 1_000, "bank", "k-rc", reference="r", now=NOW)
    assert P.post_receipt(
        owner, customer.id, 1_000, "cash", "k-rc", shift_id=str(shift.id), now=NOW
    ).replayed
    done.append("post_receipt")

    P.reverse_receipt(owner, rc.document_id, "خطأ", "k-rr", shift_id=str(shift.id), now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.reverse_receipt(owner, rc.document_id, "آخر", "k-rr", shift_id=str(shift.id), now=NOW)
    assert P.reverse_receipt(
        owner, rc.document_id, "خطأ", "k-rr", shift_id=str(shift.id), now=NOW
    ).replayed
    done.append("reverse_receipt")

    P.reverse_sale(owner, s.document_id, "غلط", "k-rs", shift_id=str(shift.id), now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.reverse_sale(owner, s.document_id, "غلط2", "k-rs", shift_id=str(shift.id), now=NOW)
    assert P.reverse_sale(
        owner, s.document_id, "غلط", "k-rs", shift_id=str(shift.id), now=NOW
    ).replayed
    done.append("reverse_sale")

    b = _bank_sale(base, shift, "k-bs")
    pay = SalePayment.objects.get(sale_id=b.document_id)
    P.confirm_bank_transfer(owner, pay.id, "confirmed", "k-cf", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.confirm_bank_transfer(owner, pay.id, "rejected", "k-cf", now=NOW)
    assert P.confirm_bank_transfer(owner, pay.id, "confirmed", "k-cf", now=NOW).replayed
    done.append("confirm_bank")

    P.post_receipt(owner, customer.id, 2_000, "cash", "k-rc2", shift_id=str(shift.id), now=NOW)
    s2 = _credit_sale(base, shift, 2_000, 3_000, "k-sale2")
    P.apply_customer_credit(owner, customer.id, "k-ap", amount=500, now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.apply_customer_credit(owner, customer.id, "k-ap", amount=600, now=NOW)
    assert P.apply_customer_credit(owner, customer.id, "k-ap", amount=500, now=NOW).replayed
    done.append("apply_credit")

    P.waive_debt(owner, customer.id, 100, "تسوية", "k-w", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.waive_debt(owner, customer.id, 100, "تسوية أخرى", "k-w", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.waive_debt(owner, customer.id, 101, "تسوية", "k-w", now=NOW)
    assert P.waive_debt(owner, customer.id, 100, "تسوية", "k-w", now=NOW).replayed
    done.append("waive")

    ob = dict(customer_id=customer.id, amount=500, as_of=dt.date(2026, 1, 1), note="أ")
    P.post_opening_balance(owner, "k-ob", now=NOW, **ob)
    for change in (
        {"amount": 501},
        {"as_of": dt.date(2026, 1, 2)},
        {"due_date": dt.date(2026, 2, 1)},
        {"note": "ب"},
    ):
        with pytest.raises(IdempotencyConflict):
            P.post_opening_balance(owner, "k-ob", now=NOW, **{**ob, **change})
    assert P.post_opening_balance(owner, "k-ob", now=NOW, **ob).replayed
    done.append("opening_balance")

    line = Sale.objects.get(pk=s2.document_id).lines.get()

    def ret(**kw):
        args = {"reason": "تالف", "reduce_debt": 1_500, **kw}
        return P.ReturnInput(
            sale_id=str(s2.document_id), lines=[P.ReturnLineInput(str(line.id), 1_000)], **args
        )

    P.post_sales_return(owner, ret(), "k-ret", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.post_sales_return(owner, ret(reduce_debt=1_000, customer_credit=500), "k-ret", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.post_sales_return(owner, ret(reason="سبب آخر"), "k-ret", now=NOW)
    assert P.post_sales_return(owner, ret(), "k-ret", now=NOW).replayed
    done.append("sales_return")

    co = P.post_cash_out(owner, shift.id, "expense", 100, "كهرباء", "k-co", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.post_cash_out(owner, shift.id, "expense", 101, "كهرباء", "k-co", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.post_cash_out(owner, shift.id, "withdrawal", 100, "كهرباء", "k-co", now=NOW)
    assert P.post_cash_out(owner, shift.id, "expense", 100, "كهرباء", "k-co", now=NOW).replayed
    done.append("cash_out")

    P.reverse_cash_out(owner, co.document_id, "خطأ", "k-rco", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.reverse_cash_out(owner, co.document_id, "خطأ2", "k-rco", now=NOW)
    assert P.reverse_cash_out(owner, co.document_id, "خطأ", "k-rco", now=NOW).replayed
    done.append("reverse_cash_out")

    with pytest.raises(IdempotencyConflict):  # مفتاح أمر آخر
        P.waive_debt(owner, customer.id, 100, "تسوية", "k-co", now=NOW)

    expected = sum(m.amount for m in shift.movements.all())
    P.close_shift(owner, shift.id, expected, "k-cl", now=NOW)
    with pytest.raises(IdempotencyConflict):
        P.close_shift(owner, shift.id, expected + 1, "k-cl", reason="فرق", now=NOW)
    assert P.close_shift(owner, shift.id, expected, "k-cl", now=NOW).replayed
    done.append("close_shift")

    assert len(done) == 13, done
    _consistent(customer)


def test_phase4_routes_return_409_on_payload_change(base):
    """حارس عبر HTTP: نفس المفتاح بحمولة مختلفة → 409 ولا كتابة ثانية."""
    owner, customer = base["users"]["owner"], base["customer"]
    P.post_opening_stock(owner, base["sugar"].id, 100_000, 1_000_000, "op")
    c = _client("owner", password="pw-owner")
    assert _do(c, "post", "/api/shift/open/", {"opening_cash": 0}, key="h-open").status_code == 201
    shift = Shift.objects.get(status="open")
    _credit_sale(base, shift, 4_000, 6_000, "h-sale")
    cid = customer.id
    b = _bank_sale(base, shift, "h-bank")
    pay = SalePayment.objects.get(sale_id=b.document_id)
    cases = [
        (
            f"/api/customers/{cid}/receipts/",
            {"amount": 500, "method": "cash"},
            {"amount": 501, "method": "cash"},
        ),
        (
            f"/api/customers/{cid}/waive/",
            {"amount": 100, "reason": "أ"},
            {"amount": 100, "reason": "ب"},
        ),
        (
            "/api/opening-balances/",
            {"customer_id": str(cid), "amount": 100, "as_of": "2026-01-01", "note": "أ"},
            {"customer_id": str(cid), "amount": 100, "as_of": "2026-01-01", "note": "ب"},
        ),
        (
            f"/api/bank-payments/{pay.id}/decision/",
            {"decision": "confirmed"},
            {"decision": "rejected"},
        ),
    ]
    for i, (url, body, other) in enumerate(cases):
        key = f"h-{i}"
        first = _do(c, "post", url, body, key=key)
        assert first.status_code in (200, 201), (url, first.content)
        conflict = _do(c, "post", url, other, key=key)
        assert conflict.status_code == 409, (url, conflict.status_code, conflict.content)
        again = _do(c, "post", url, body, key=key)
        assert again.status_code == 200 and again.json()["replayed"] is True, (url, again.content)
    rc = CustomerReceipt.objects.filter(kind="collection").first()
    url = f"/api/receipts/{rc.id}/reverse/"
    assert _do(c, "post", url, {"reason": "أ"}, key="h-rev").status_code in (200, 201)
    assert _do(c, "post", url, {"reason": "ب"}, key="h-rev").status_code == 409
    _consistent(customer)
