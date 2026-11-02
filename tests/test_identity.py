"""المرحلة 6: تخصيص هوية المتجر ولغة الإيصال."""

import base64

import pytest
from django.test import Client
from PIL import Image

from backend.api.auth import set_pin
from backend.core import store_settings
from backend.core.branding import SIGNATURE_AR, SIGNATURE_EN
from backend.printing import receipt as R
from backend.printing.sale_receipt import receipt_lang
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


@pytest.fixture(autouse=True)
def _reset_langs():
    store_settings.update(language="ar", receipt_language="ar")
    yield
    store_settings.update(language="ar", receipt_language="ar")


@pytest.fixture
def clients(base):
    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    return {
        "manager": _client("manager", password="pw-manager"),
        "cashier": _client("cashier", pin="1111"),
    }


def test_manager_customizes_identity_signature_stays(clients):
    c = clients["manager"]
    r = c.put(
        "/api/settings/identity/",
        {
            "name": "بقالة النيل",
            "name_latin": "Nile Grocery",
            "welcome_text": "أهلاً بكم",
            "identity_color": "#0F766E",
            "identity_overlay": 60,
            "receipt_language": "en",
            "language": "en",
            "signature": {"ar": "x", "en": "y"},
        },
        content_type="application/json",
    )
    assert r.status_code == 200, r.json()
    d = r.json()
    assert (d["name"], d["identity_color"], d["identity_overlay"]) == ("بقالة النيل", "#0F766E", 60)
    assert d["signature"] == {"ar": SIGNATURE_AR, "en": SIGNATURE_EN}
    assert receipt_lang() == "en"
    pub = Client()
    pub.get("/", {"boot": TEST_BOOT_SECRET})
    p = pub.get("/api/identity/").json()
    assert p["welcome_text"] == "أهلاً بكم" and p["language"] == "en" and "phone" not in p


@pytest.mark.parametrize(
    "body",
    [
        {"identity_color": "red"},
        {"identity_overlay": 90},
        {"name": ""},
        {"welcome_text": "x" * 200},
        {"receipt_language": "fr"},
    ],
)
def test_invalid_identity_rejected(clients, body):
    r = clients["manager"].put("/api/settings/identity/", body, content_type="application/json")
    assert r.status_code == 422


def test_cashier_cannot_change_identity(clients):
    c = clients["cashier"]
    assert c.get("/api/settings/identity/").status_code == 200
    r = c.put("/api/settings/identity/", {"name": "x"}, content_type="application/json")
    assert r.status_code == 403
    r = c.post(
        "/api/identity/logo/",
        {"data_base64": base64.b64encode(PNG).decode()},
        content_type="application/json",
    )
    assert r.status_code == 403


def test_logo_upload_type_checked_served_and_replaced(clients):
    c = clients["manager"]
    up = c.post(
        "/api/identity/logo/",
        {"data_base64": base64.b64encode(PNG).decode()},
        content_type="application/json",
    )
    assert up.status_code == 201 and up.json()["logo_url"] == "/api/identity/logo/"
    got = c.get("/api/identity/logo/")
    assert got.status_code == 200 and got["Content-Type"] == "image/png"
    for bad in (b"<svg onload=alert(1)>", b"MZ\x90\x00", b""):
        r = c.post(
            "/api/identity/image/",
            {"data_base64": base64.b64encode(bad).decode()},
            content_type="application/json",
        )
        assert r.status_code == 422
    assert c.delete("/api/identity/logo/").json()["logo_url"] is None
    assert c.get("/api/identity/logo/").status_code == 404


def _sample(lang):
    from dataclasses import replace
    from datetime import datetime

    data = R.sample_test_receipt(datetime(2026, 11, 2, 10, 0))
    return replace(data, lang=lang, totals=[("نقداً", "9,050")], footer_lines=["الكاشير: Ali"])


def test_english_receipt_renders_and_differs_from_arabic():
    for paper in (58, 80):
        ar = R.render(_sample("ar"), paper)
        en = R.render(_sample("en"), paper)
        assert ar.mode == en.mode == "1" and en.width == R.PAPER_WIDTHS[paper]
        assert ar.tobytes() != en.tobytes()
        assert isinstance(en, Image.Image)
