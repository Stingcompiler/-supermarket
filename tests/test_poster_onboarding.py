"""المرحلة 7، الدفعة 3: صفحة ما قبل الواجهة بأسلوب البوستر، ومتابعة الإعداد الأول."""

import pytest
from django.test import Client

from backend.core import store_settings
from tests.conftest import TEST_BOOT_SECRET


def test_launcher_page_escapes_text_and_shows_poster_corners():
    from launcher.main import _page

    page = _page("عنوان <b>", "<script>alert(1)</script>", loading=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    assert "عنوان &lt;b&gt;" in page
    for marker in ("RAF · STORE MANAGEMENT", "يعمل دون إنترنت", "مدعوم من ستينج سيستم"):
        assert marker in page
    bar = '<div class="track">'
    assert bar in page and bar not in _page("t", "b")  # شريط التحميل لصفحة التحميل فقط


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


@pytest.fixture(autouse=True)
def _reset():
    store_settings.update(onboarding={})
    yield
    store_settings.update(onboarding={})


@pytest.mark.django_db
def test_onboarding_steps_progress_and_permissions(base):
    from backend.api.auth import set_pin

    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    owner = _client("owner", password="pw-owner")
    cashier = _client("cashier", pin="1111")
    s = owner.get("/api/setup/onboarding/").json()
    assert s["remaining"] == 6 and set(s["steps"]) == {
        "license",
        "import",
        "devices",
        "staff",
        "backup",
        "trial",
    }
    r = owner.put(
        "/api/setup/onboarding/",
        {"step": "license", "state": "skipped"},
        content_type="application/json",
    )
    assert r.status_code == 200 and r.json()["remaining"] == 5
    assert (
        owner.put(
            "/api/setup/onboarding/",
            {"step": "nope", "state": "done"},
            content_type="application/json",
        ).status_code
        == 422
    )
    assert (
        owner.put(
            "/api/setup/onboarding/",
            {"step": "staff", "state": "maybe"},
            content_type="application/json",
        ).status_code
        == 422
    )
    assert cashier.get("/api/setup/onboarding/").status_code == 200
    assert (
        cashier.put(
            "/api/setup/onboarding/",
            {"step": "staff", "state": "done"},
            content_type="application/json",
        ).status_code
        == 403
    )
