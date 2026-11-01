"""بوابة المرحلة 2 عبر HTTP على launcher حقيقي (headless) وثلاثة مجلدات بيانات:
المتجر، المدير (وضع القراءة)، وجهاز ثالث نظيف (استعادة). الأرقام معلومة مسبقاً.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "launcher" / "main.py"


class App:
    def __init__(self, tmp: Path, name: str):
        self.data = tmp / name
        info, self.stop = tmp / f"{name}.json", tmp / f"{name}.stop"
        info.unlink(missing_ok=True)  # إعادة تشغيل على نفس المجلد: لا معلومات قديمة
        self.stop.unlink(missing_ok=True)
        env = {
            "RAF_DATA_DIR": str(self.data),
            "RAF_SECRETS_BACKEND": "memory",
            "PATH": "/usr/bin:/bin",
        }
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(MAIN),
                "--headless",
                "--info-file",
                str(info),
                "--stop-file",
                str(self.stop),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=env,
        )
        deadline = time.monotonic() + 40
        while not (info.exists() and info.read_text()):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"launcher {name} failed: {self.proc.stderr.read().decode()}")
            time.sleep(0.1)
        self.info = json.loads(info.read_text())
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.opener.open(f"{self.base}/?boot={self.info['boot']}").read()

    @property
    def base(self):
        return self.info["base_url"]

    def _csrf(self):
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def call(self, method, path, body=None, key=None, expect=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json", "X-CSRFToken": self._csrf()}
        if method != "GET" and key is None:
            key = uuid.uuid4().hex
        if key:
            headers["Idempotency-Key"] = key
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=60) as r:
                status, payload = r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            status, payload = e.code, json.loads(e.read() or b"null")
        if expect is not None:
            assert status == expect, (path, status, payload)
        return status, payload

    def close(self):
        self.stop.touch()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture
def apps(tmp_path):
    started = []

    def make(name):
        app = App(tmp_path, name)
        started.append(app)
        return app

    yield make
    for app in started:
        app.close()


def _numbers(app, customer_id, product_id):
    _, cust = app.call("GET", f"/api/customers/{customer_id}/", expect=200)
    _, products = app.call("GET", "/api/products/?q=SUG", expect=200)
    _, dash = app.call("GET", "/api/dashboard/", expect=200)
    return {
        "debt": cust["receivable"],
        "stock": next(p for p in products if p["id"] == product_id)["stock_milli"],
        "sales_today": dash["sales_today"]["total"],
        "collections": dash["collections_today"]["total"],
    }


EXPECTED = {"debt": 3_000, "stock": 14_000, "sales_today": 9_000, "collections": 2_000}


def test_phase2_gate_over_http(apps, tmp_path):
    store = apps("store")
    # الإعداد الأول
    _, s = store.call(
        "POST",
        "/api/setup/start/",
        {
            "store_name": "بقالة النيل",
            "owner_username": "owner",
            "owner_display_name": "المالك",
            "owner_password": "pass-1234",
        },
        expect=200,
    )
    phrase = " ".join(s["phrase"])
    store.call(
        "POST",
        "/api/setup/finish/",
        {
            "token": s["token"],
            "words": {str(p): s["phrase"][p - 1] for p in s["confirm_positions"]},
        },
        expect=201,
    )
    _, cashier = store.call(
        "POST",
        "/api/staff/",
        {
            "username": "cash",
            "display_name": "الكاشير",
            "role": "cashier",
            "password": "pass-1234",
            "pin": "1111",
        },
        expect=201,
    )
    _, product = store.call(
        "POST",
        "/api/products/",
        {
            "name_ar": "سكر",
            "sku": "SUG",
            "unit_name": "عبوة",
            "sale_price": 1_500,
            "opening_qty_milli": 20_000,
            "opening_cost_milli": 1_000_000,
        },
        expect=201,
    )
    _, customer = store.call(
        "POST",
        "/api/customers/",
        {"name": "أحمد", "credit_allowed": True, "credit_limit": 10_000},
        expect=201,
    )
    store.call("POST", "/api/auth/logout/", {})
    store.call("POST", "/api/auth/login/", {"username": "cash", "pin": "1111"}, expect=200)

    _, opened = store.call("POST", "/api/shift/open/", {"opening_cash": 5_000}, expect=201)
    sale_body = {
        "lines": [{"product_id": product["id"], "qty_milli": 6_000}],
        "payments": [{"method": "cash", "amount": 4_000}, {"method": "credit", "amount": 5_000}],
        "customer_id": customer["id"],
    }
    store.call("POST", "/api/sales/", sale_body, key="gate-sale", expect=201)
    _, replay = store.call("POST", "/api/sales/", sale_body, key="gate-sale", expect=200)
    assert replay["replayed"]
    store.call(
        "POST",
        f"/api/customers/{customer['id']}/receipts/",
        {"amount": 2_000, "method": "cash"},
        expect=201,
    )
    _, closed = store.call(
        "POST", f"/api/shift/{opened['shift']['id']}/close/", {"counted_cash": 11_000}, expect=200
    )
    assert closed["summary"]["expected_cash"] == 11_000 and closed["summary"]["difference"] == 0
    assert closed["backup"][0]["ok"], closed["backup"]
    archive_path = closed["backup"][0]["job"]["artifact"]["path"]
    assert _numbers(store, customer["id"], product["id"]) == EXPECTED

    # جهاز المدير: نسخة للقراءة بلا إعداد، وPOST يُرفض 403، والأرقام نفسها
    manager = apps("manager")
    _, summary = manager.call("POST", "/api/backup/inspect/", {"path": archive_path}, expect=200)
    assert summary["store_name"] == "بقالة النيل" and summary["compatible"]
    status, _ = manager.call(
        "POST", "/api/reader/open/", {"path": archive_path, "phrase": "wrong " * 12}
    )
    assert status == 422
    _, opened_reader = manager.call(
        "POST", "/api/reader/open/", {"path": archive_path, "phrase": phrase}, expect=200
    )
    assert opened_reader["reader"]["store_name"] == "بقالة النيل"
    _, st = manager.call("GET", "/api/status/", expect=200)
    assert st["mode"] == "reader"
    assert _numbers(manager, customer["id"], product["id"]) == EXPECTED
    for path, body in (
        ("/api/shift/open/", {"opening_cash": 0}),
        ("/api/sales/", sale_body),
        (f"/api/customers/{customer['id']}/receipts/", {"amount": 1, "method": "cash"}),
    ):
        status, payload = manager.call("POST", path, body)
        assert status == 403 and payload["error"] == "read_only", path
    _, again = manager.call("POST", "/api/reader/exit/", {}, expect=200)
    _, st = manager.call("GET", "/api/status/", expect=200)
    assert st["mode"] == "store" and not st["setup_completed"]  # القاعدة الحية للمدير لم تُمس

    # جهاز ثالث نظيف: استعادة كاملة بالعبارة
    fresh = apps("fresh")
    status, payload = fresh.call(
        "POST",
        "/api/restore/",
        {"path": archive_path, "phrase": phrase, "confirm_store_name": "غلط"},
    )
    assert status == 422 and payload["error"] == "confirm_mismatch"
    _, restored = fresh.call(
        "POST",
        "/api/restore/",
        {"path": archive_path, "phrase": phrase, "confirm_store_name": "بقالة النيل"},
        expect=200,
    )
    assert restored["restart_required"]
    fresh.close()
    fresh2 = App(tmp_path, "fresh")  # إعادة تشغيل على نفس المجلد
    try:
        _, st = fresh2.call("GET", "/api/status/", expect=200)
        assert st["setup_completed"] and st["store_name"] == "بقالة النيل"
        fresh2.call(
            "POST", "/api/auth/login/", {"username": "owner", "password": "pass-1234"}, expect=200
        )
        assert _numbers(fresh2, customer["id"], product["id"]) == EXPECTED
    finally:
        fresh2.close()
