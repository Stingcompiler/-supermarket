"""2ب.1–2ب.3: API داخل العملية (المصادقة، الإعداد، الصلاحيات، البيع، العملاء، الوردية)."""

import uuid

import pytest
from django.test import Client

from backend.accounts.models import User
from backend.api.auth import set_pin
from backend.core import store_settings
from backend.core.models import Store
from backend.sales.models import Sale
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def _client():
    c = Client()
    assert c.get("/", {"boot": TEST_BOOT_SECRET}).status_code == 302
    return c


def _post(c, url, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return c.post(url, body or {}, content_type="application/json", headers=headers)


def _login(c, username, **cred):
    r = _post(c, "/api/auth/login/", {"username": username, **cred})
    assert r.status_code == 200, r.json()
    return r.json()["user"]


@pytest.fixture
def staff(base):
    cashier = base["users"]["cashier"]
    manager = base["users"]["manager"]
    for u, pin in ((cashier, "1111"), (manager, "2222")):
        set_pin(u, pin)
        u.save()
    return base


# ---------- الإعداد الأول ----------


def test_setup_flow_phrase_shown_once_and_confirmed():
    c = _client()
    assert c.get("/api/status/").json()["setup_completed"] is False
    r = _post(
        c,
        "/api/setup/start/",
        {
            "store_name": "بقالة النيل",
            "owner_username": "musab",
            "owner_display_name": "مصعب",
            "owner_password": "pass-1234",
        },
    )
    assert r.status_code == 200
    body = r.json()
    words, positions = body["phrase"], body["confirm_positions"]
    assert len(words) == 12 and len(positions) == 3
    wrong = {str(p): "zzz" for p in positions}
    assert (
        _post(c, "/api/setup/finish/", {"token": body["token"], "words": wrong}).status_code == 422
    )
    assert not Store.objects.exists()
    good = {str(p): words[p - 1].upper() + " " for p in positions}
    r = _post(c, "/api/setup/finish/", {"token": body["token"], "words": good})
    assert r.status_code == 201 and r.json()["user"]["role"] == "owner"
    store = Store.objects.get()
    assert store.setup_completed and len(bytes(store.kdf_salt)) == 16
    assert store_settings.load()["backup_key_fingerprint"]
    # العبارة لا تظهر في أي ملف بالقاعدة أو الإعدادات
    from backend.platform import paths

    joined = " ".join(words)
    assert joined not in (paths.data_dir() / "settings.json").read_text(encoding="utf-8")
    assert c.get("/api/auth/me/").json()["user"]["username"] == "musab"
    assert (
        _post(
            c,
            "/api/setup/start/",
            {
                "store_name": "x",
                "owner_username": "abc",
                "owner_display_name": "x",
                "owner_password": "pass-1234",
            },
        ).status_code
        == 409
    )


# ---------- الدخول ----------


def test_login_password_and_pin_rules(staff):
    c = _client()
    assert c.get("/api/dashboard/").status_code in (401, 403)
    users = c.get("/api/auth/users/").json()
    assert {u["username"] for u in users} >= {"owner", "cashier"}
    assert _post(c, "/api/auth/login/", {"username": "owner", "pin": "1234"}).status_code == 401
    _login(c, "owner", password="pw-owner")
    assert c.get("/api/dashboard/").status_code == 200
    _post(c, "/api/auth/logout/")
    assert c.get("/api/auth/me/").status_code in (401, 403)
    _login(c, "cashier", pin="1111")


def test_pin_lockout_after_five_attempts(staff):
    c = _client()
    for i in range(4):
        r = _post(c, "/api/auth/login/", {"username": "cashier", "pin": "9999"})
        assert r.status_code == 401 and r.json()["remaining_attempts"] == 4 - i
    r = _post(c, "/api/auth/login/", {"username": "cashier", "pin": "9999"})
    assert r.status_code == 423 and "locked_until" in r.json()
    assert _post(c, "/api/auth/login/", {"username": "cashier", "pin": "1111"}).status_code == 423


def test_reports_role_cannot_sell(staff):
    c = _client()
    _login(c, "reports", password="pw-reports")
    assert c.get("/api/dashboard/").status_code == 200
    assert _post(c, "/api/shift/open/", {"opening_cash": 0}, key="k").status_code == 403


# ---------- المسار الرأسي عبر HTTP ----------


def _setup_store(c, base):
    _login(c, "owner", password="pw-owner")
    r = _post(
        c,
        "/api/products/",
        {
            "name_ar": "سكر",
            "sku": "SUG",
            "unit_name": "عبوة",
            "sale_price": 1_500,
            "barcode": "6251234567890",
            "opening_qty_milli": 20_000,
            "opening_cost_milli": 1_000_000,
        },
        key="p1",
    )
    assert r.status_code == 201, r.json()
    product = r.json()
    r = _post(
        c,
        "/api/customers/",
        {"name": "عثمان", "phone": "0911111111", "credit_allowed": True, "credit_limit": 10_000},
    )
    assert r.status_code == 201
    return product, r.json()


def test_sale_idempotency_conflict_and_supervisor(staff):
    c = _client()
    product, customer = _setup_store(c, staff)
    _post(c, "/api/auth/logout/")
    _login(c, "cashier", pin="1111")
    assert (
        _post(c, "/api/sales/", {"lines": [], "payments": []}, key="s0").status_code == 422
    )  # لا وردية
    assert _post(c, "/api/shift/open/", {"opening_cash": 5_000}, key="sh").status_code == 201

    by_code = c.get("/api/products/barcode/6251234567890/")
    assert by_code.status_code == 200 and by_code.json()["stock_milli"] == 20_000
    assert c.get("/api/products/barcode/000/").status_code == 404

    sale = {
        "lines": [{"product_id": product["id"], "qty_milli": 6_000}],
        "payments": [{"method": "cash", "amount": 4_000}, {"method": "credit", "amount": 5_000}],
        "customer_id": customer["id"],
    }
    r1 = _post(c, "/api/sales/", sale, key="sale-A")
    assert r1.status_code == 201, r1.json()
    assert (
        r1.json()["sale"]["number"] == "SAL-000001" and r1.json()["result"]["debt_after"] == 5_000
    )
    r2 = _post(c, "/api/sales/", sale, key="sale-A")
    assert (
        r2.status_code == 200
        and r2.json()["replayed"]
        and r2.json()["sale"]["id"] == r1.json()["sale"]["id"]
    )
    changed = {**sale, "note": "مختلف"}
    assert _post(c, "/api/sales/", changed, key="sale-A").status_code == 409
    assert Sale.objects.count() == 1
    assert _post(c, "/api/sales/", sale).status_code == 400  # بلا مفتاح

    # تجاوز السقف: 6 وحدات آجل أخرى = 14,000 > 10,000
    over = {
        "lines": [{"product_id": product["id"], "qty_milli": 6_000}],
        "payments": [{"method": "credit", "amount": 9_000}],
        "customer_id": customer["id"],
    }
    r = _post(c, "/api/sales/", over, key="sale-B")
    assert r.status_code == 422 and r.json()["error"] == "credit_limit_exceeded"
    assert r.json()["debt_after"] == 14_000
    bad = {**over, "supervisor": {"username": "manager", "pin": "0000"}}
    assert _post(c, "/api/sales/", bad, key="sale-C").status_code == 403
    ok = {**over, "supervisor": {"username": "manager", "pin": "2222"}}
    r = _post(c, "/api/sales/", ok, key="sale-D")
    assert r.status_code == 201 and r.json()["result"]["approved_by"] == str(
        staff["users"]["manager"].id
    )
    # المال أعداد صحيحة فقط
    assert (
        _post(
            c,
            "/api/sales/",
            {**sale, "payments": [{"method": "cash", "amount": 9000.5}]},
            key="sale-E",
        ).status_code
        == 400
    )


def test_customer_similarity_and_statement(staff):
    c = _client()
    product, customer = _setup_store(c, staff)
    r = _post(c, "/api/customers/", {"name": "علي", "phone": "0911111111"})
    assert r.status_code == 409 and r.json()["similar"][0]["name"] == "عثمان"
    assert (
        _post(
            c, "/api/customers/", {"name": "علي", "phone": "0911111111", "confirm_similar": True}
        ).status_code
        == 201
    )

    _post(c, "/api/shift/open/", {"opening_cash": 0}, key="sh")
    _post(
        c,
        "/api/sales/",
        {
            "lines": [{"product_id": product["id"], "qty_milli": 2_000}],
            "payments": [{"method": "bank", "amount": 3_000, "reference": "BK-9"}],
            "customer_id": customer["id"],
        },
        key="s1",
    )
    st = c.get(f"/api/customers/{customer['id']}/statement/").json()
    assert st["customer"]["receivable"] == 3_000 and st["customer"]["pending_bank"] == 3_000
    assert st["pending_transfers"][0]["reference"] == "BK-9"
    assert st["open_entries"][0]["ref"] == "SAL-000001"

    r = _post(
        c,
        f"/api/customers/{customer['id']}/receipts/",
        {"amount": 4_000, "method": "cash"},
        key="r1",
    )
    assert r.status_code == 201 and r.json()["credit"] == 1_000 and r.json()["allocated"] == 3_000
    # التحويل المعلّق بعد سداد الدين نقداً: تأكيده يذهب رصيداً مقدماً
    pid = st["pending_transfers"][0]["id"]
    r = _post(c, f"/api/bank-payments/{pid}/decision/", {"decision": "confirmed"}, key="b1")
    assert r.status_code == 200
    cust = c.get(f"/api/customers/{customer['id']}/").json()
    assert (cust["receivable"], cust["credit"], cust["pending_bank"]) == (0, 4_000, 0)


def test_shift_close_runs_backup_and_reports_truthfully(staff, tmp_path, monkeypatch):
    from backend.backup import crypto

    crypto.store_device_key(
        staff["store"].id,
        crypto.derive_key("abandon " * 11 + "about", bytes(staff["store"].kdf_salt)),
    )
    c = _client()
    product, customer = _setup_store(c, staff)
    shift = _post(c, "/api/shift/open/", {"opening_cash": 5_000}, key="sh").json()["shift"]
    _post(
        c,
        "/api/sales/",
        {
            "lines": [{"product_id": product["id"], "qty_milli": 2_000}],
            "payments": [{"method": "cash", "amount": 3_000}],
        },
        key="s1",
    )
    preview = c.get("/api/shift/current/").json()["shift"]
    assert preview["expected_cash"] == 8_000 and preview["cash_sales"] == 3_000
    r = _post(c, f"/api/shift/{shift['id']}/close/", {"counted_cash": 7_900}, key="c1")
    assert r.status_code == 422 and r.json()["difference"] == -100
    # الاعتماد في الخادم فشل، فلا نسخة
    monkeypatch.setattr(
        "backend.api.views_backup.archive.create_backup",
        lambda *a, **k: (_ for _ in ()).throw(
            __import__("backend.backup.errors", fromlist=["BackupError"]).BackupError("القرص ممتلئ")
        ),
    )
    r = _post(
        c, f"/api/shift/{shift['id']}/close/", {"counted_cash": 7_900, "reason": "عجز"}, key="c2"
    )
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["difference"] == -100
    assert body["backup"] == [{"destination": "local", "ok": False, "detail": "القرص ممتلئ"}]
    assert c.get("/api/shift/current/").json()["shift"] is None


def test_print_sale_failure_keeps_sale(staff, tmp_path, monkeypatch):
    c = _client()
    product, customer = _setup_store(c, staff)
    _post(c, "/api/shift/open/", {"opening_cash": 0}, key="sh")
    sale = _post(
        c,
        "/api/sales/",
        {
            "lines": [{"product_id": product["id"], "qty_milli": 1_000}],
            "payments": [{"method": "cash", "amount": 1_500}],
        },
        key="s1",
    ).json()["sale"]
    r = _post(c, f"/api/sales/{sale['id']}/print/", {})
    assert r.status_code == 422 and not r.json()["ok"]  # لا طابعة محددة
    monkeypatch.setenv("RAF_PRINT_FILE_DIR", str(tmp_path))
    store_settings.update(printer_id=f"file:{tmp_path}", paper_mm=58)
    r = _post(c, f"/api/sales/{sale['id']}/print/", {"copy": True})
    assert r.status_code == 200 and r.json()["ok"]
    assert open(r.json()["detail"], "rb").read().startswith(b"\x1b@")
    store_settings.update(printer_id="file:/nonexistent-printer-dir")
    r = _post(c, f"/api/sales/{sale['id']}/print/", {})
    assert r.status_code == 502
    assert Sale.objects.get(pk=uuid.UUID(sale["id"])).status == "posted"


def test_reader_mode_middleware_blocks_writes(staff):
    from backend.core import runtime

    c = _client()
    _login(c, "owner", password="pw-owner")
    runtime.set_mode(runtime.READER, {"store_name": "x"})
    try:
        r = _post(c, "/api/shift/open/", {"opening_cash": 0}, key="k")
        assert r.status_code == 403 and r.json()["error"] == "read_only"
        assert _post(c, "/api/customers/", {"name": "x"}).status_code == 403
        assert c.get("/api/dashboard/").status_code == 200
        assert _post(c, "/api/auth/logout/").status_code == 200  # مسموح
    finally:
        runtime.set_mode(runtime.STORE)


def test_staff_creation_owner_only(staff):
    c = _client()
    _login(c, "manager", password="pw-manager")
    body = {
        "username": "cash2",
        "display_name": "ك2",
        "role": "cashier",
        "password": "pass-1234",
        "pin": "3333",
    }
    assert _post(c, "/api/staff/", body).status_code == 403
    _post(c, "/api/auth/logout/")
    _login(c, "owner", password="pw-owner")
    assert _post(c, "/api/staff/", body).status_code == 201
    assert User.objects.get(username="cash2").pin_hash


def test_api_writes_require_csrf(staff):
    c = Client(enforce_csrf_checks=True)
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    assert r.status_code == 403 and r.json()["error"] == "csrf"
    c.get("/")
    token = c.cookies["csrftoken"].value
    r = c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
        headers={"X-CSRFToken": token},
    )
    assert r.status_code == 200


def test_reader_mode_password_login_never_writes(staff, monkeypatch):
    """ترقية تجزئة كلمة المرور لا تُكتب في وضع القراءة (القاعدة mode=ro)."""
    from backend.core import runtime

    saves = []
    monkeypatch.setattr(User, "save", lambda self, *a, **k: saves.append(k))
    c = _client()
    runtime.set_mode(runtime.READER, {"store_name": "x"})
    try:
        r = _post(c, "/api/auth/login/", {"username": "owner", "password": "pw-owner"})
        assert r.status_code == 200
        assert (
            _post(c, "/api/auth/login/", {"username": "cashier", "pin": "1111"}).status_code == 401
        )
    finally:
        runtime.set_mode(runtime.STORE)
    assert saves == []
