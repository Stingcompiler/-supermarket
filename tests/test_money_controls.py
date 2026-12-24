"""D-163: مرجع بنكك المكرر، البيع تحت التكلفة، قفل كلمة المرور، والعدّ قبل كشف المتوقع."""

import datetime as dt

import pytest
from django.utils import timezone

from backend.accounts.models import User
from backend.alerts.models import AlertOccurrence
from backend.api import auth
from backend.core.models import AuditEvent
from backend.inventory.models import StockBalance
from backend.sales.models import Sale
from backend.services import posting
from tests.test_api import _client, _login, _post, staff  # noqa: F401

pytestmark = pytest.mark.django_db


def _as(username):
    c = _client()
    cred = {
        "owner": {"password": "pw-owner"},
        "manager": {"pin": "2222"},
        "cashier": {"pin": "1111"},
    }
    _login(c, username, **cred[username])
    return c


@pytest.fixture
def shop(staff):  # noqa: F811
    posting.post_opening_stock(
        staff["users"]["owner"], staff["sugar"].id, 50_000, 1_000_000, "stock"
    )
    cashier = _as("cashier")
    r = _post(cashier, "/api/shift/open/", {"opening_cash": 5_000}, key="open")
    assert r.status_code == 201
    return {**staff, "c": cashier, "owner": _as("owner"), "shift": r.json()["shift"]}


def _sale(shop, key, method="cash", **extra):
    price = shop["sugar"].sale_price
    payment = {"method": method, "amount": price, **extra.pop("payment", {})}
    body = {"lines": [{"product_id": str(shop["sugar"].id), "qty_milli": 1_000}], **extra}
    if method == "bank":
        body["customer_id"] = str(shop["customer"].id)
    return _post(shop["c"], "/api/sales/", {**body, "payments": [payment]}, key=key)


# ---------- مرجع بنكك ----------


def test_reused_bank_reference_warns_then_is_recorded(shop):
    assert _sale(shop, "a", "bank", payment={"reference": "TX 100-5"}).status_code == 201
    # الأرقام العربية والمسافات لا تُخفي أنه الإشعار نفسه
    again = {"reference": "tx١٠٠٥"}
    r = _sale(shop, "b", "bank", payment=again)
    assert r.status_code == 409 and r.json()["error"] == "duplicate_reference"
    assert [u["number"] for u in r.json()["uses"]] == ["SAL-000001"]
    assert Sale.objects.count() == 1
    r = _sale(shop, "b", "bank", payment=again, confirm_duplicate_reference=True)
    assert r.status_code == 201
    event = AuditEvent.objects.get(action="bank.duplicate_reference")
    assert event.payload["used_in"] == "SAL-000001"
    assert _sale(shop, "c", "bank", payment={"reference": "TX-2"}).status_code == 201


def test_retrying_the_same_bank_sale_is_not_a_duplicate_of_itself(shop):
    first = _sale(shop, "a", "bank", payment={"reference": "TX1"})
    retry = _sale(shop, "a", "bank", payment={"reference": "TX1"})
    assert retry.status_code == 200 and retry.json()["sale"]["id"] == first.json()["sale"]["id"]


def test_reference_check_covers_receipts_and_confirmation(shop):
    _sale(shop, "a", "bank", payment={"reference": "R7"})
    url = f"/api/customers/{shop['customer'].id}/receipts/"
    body = {"amount": 100, "method": "bank", "reference": "R7"}
    assert _post(shop["c"], url, body, key="r").status_code == 409
    ok = _post(shop["c"], url, {**body, "confirm_duplicate_reference": True}, key="r")
    assert ok.status_code == 201
    pending = shop["owner"].get("/api/bank-payments/").json()[0]
    assert pending["duplicate_of"] == [ok.json()["number"]]
    decide = f"/api/bank-payments/{pending['id']}/decision/"
    r = _post(shop["owner"], decide, {"decision": "confirmed"}, key="d")
    assert r.status_code == 409 and r.json()["error"] == "duplicate_reference"
    yes = {"decision": "confirmed", "confirm_duplicate_reference": True}
    assert _post(shop["owner"], decide, yes, key="d").status_code == 200
    # إعادة الطلب نفسه بلا العلم تعيد نتيجته لا تنبيهاً
    assert _post(shop["owner"], decide, {"decision": "confirmed"}, key="d").json()["replayed"]


def test_rejected_transfer_frees_its_reference(shop):
    _sale(shop, "a", "bank", payment={"reference": "R9"})
    pending = shop["owner"].get("/api/bank-payments/").json()[0]
    decide = f"/api/bank-payments/{pending['id']}/decision/"
    assert _post(shop["owner"], decide, {"decision": "rejected"}, key="d").status_code == 200
    assert _sale(shop, "b", "bank", payment={"reference": "R9"}).status_code == 201


# ---------- البيع تحت التكلفة ----------


def _set_cost(shop, pounds):
    StockBalance.objects.filter(product=shop["sugar"]).update(avg_cost_milli=pounds * 1_000)


def test_sale_below_cost_alerts_the_owner_only_and_once(shop):
    price = shop["sugar"].sale_price
    _set_cost(shop, price + 200)
    assert _sale(shop, "a").status_code == 201
    assert _sale(shop, "b").status_code == 201
    alert = AlertOccurrence.objects.get(rule_id="below_cost")
    assert alert.detail["loss"] == 200 and alert.seen_count == 2
    rules = lambda c: {i["rule"] for i in c.get("/api/alerts/").json()["items"]}  # noqa: E731
    assert "below_cost" in rules(shop["owner"])
    assert "below_cost" not in rules(shop["c"]) | rules(_as("manager"))


def test_invoice_discount_can_push_a_line_below_cost(shop):
    price = shop["sugar"].sale_price
    _set_cost(shop, price)
    assert _sale(shop, "a").status_code == 201
    assert not AlertOccurrence.objects.filter(rule_id="below_cost").exists()  # بالتكلفة تماماً
    sale = {
        "lines": [{"product_id": str(shop["sugar"].id), "qty_milli": 1_000}],
        "payments": [{"method": "cash", "amount": price - 50}],
        "discount": 50,
    }
    assert _post(shop["owner"], "/api/sales/", sale, key="b").status_code == 201
    assert AlertOccurrence.objects.get(rule_id="below_cost").detail["loss"] == 50


# ---------- قفل كلمة المرور ----------


def _password(value):
    body = {"username": "owner", "password": value}
    return _client().post("/api/auth/login/", body, content_type="application/json")


def test_password_locks_after_ten_wrong_attempts_then_opens(staff):  # noqa: F811
    codes = [_password("wrong").status_code for _ in range(auth.PASSWORD_MAX_ATTEMPTS)]
    assert codes == [401] * 9 + [423]
    r = _password("pw-owner")  # الصحيحة أيضاً أثناء القفل
    assert r.status_code == 423 and r.json()["locked_until"]
    User.objects.filter(username="owner").update(
        password_locked_until=timezone.now() - dt.timedelta(seconds=1)
    )
    assert _password("pw-owner").status_code == 200
    owner = User.objects.get(username="owner")
    assert owner.password_failed_attempts == 0 and owner.password_locked_until is None


def test_success_resets_the_counter_and_pin_is_independent(staff):  # noqa: F811
    for _ in range(9):
        _password("wrong")
    assert _password("pw-owner").status_code == 200
    assert _password("wrong").status_code == 401  # العدّ بدأ من جديد
    manager = User.objects.get(username="manager")
    manager.password_locked_until = timezone.now() + dt.timedelta(minutes=5)
    manager.save()
    _as("manager")  # الرقم السري يعمل رغم قفل كلمة المرور


# ---------- العدّ قبل كشف المتوقع ----------


def test_cashier_counts_before_seeing_the_expected_cash(shop):
    _sale(shop, "a")
    price = shop["sugar"].sale_price
    hidden = shop["c"].get("/api/shift/current/").json()["shift"]
    assert hidden["expected_cash"] is None and hidden["cash_sales"] is None
    dash = shop["c"].get("/api/dashboard/").json()
    assert dash["shift"]["expected_cash"] is None and dash["cash_in_drawer"] is None
    seen = shop["owner"].get("/api/shift/current/").json()["shift"]
    assert seen["expected_cash"] == 5_000 + price
    url = f"/api/shift/{shop['shift']['id']}/count/"
    r = _post(shop["c"], url, {"counted_cash": 5_000})
    assert r.json()["difference"] == -price
    assert r.json()["shift"]["expected_cash"] == 5_000 + price
    _post(shop["c"], url, {"counted_cash": 5_000 + price})
    counts = AuditEvent.objects.filter(action="shift.count").order_by("sequence")
    assert [e.payload["counted_cash"] for e in counts] == [5_000, 5_000 + price]


def test_count_rejects_bad_input_and_closed_shift(shop):
    url = f"/api/shift/{shop['shift']['id']}/count/"
    for bad in (None, -1, "5", True, 2.5):
        assert _post(shop["c"], url, {"counted_cash": bad}).status_code == 422
    close = f"/api/shift/{shop['shift']['id']}/close/"
    assert _post(shop["c"], close, {"counted_cash": 5_000}, key="x").status_code == 200
    assert _post(shop["c"], url, {"counted_cash": 5_000}).status_code == 409
