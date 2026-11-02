"""المرحلة 6: الإنجليزية كاملة — تطابق مفاتيح الواجهة وتغطية رسائل الخادم وترجمتها وقت الطلب."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import Client

from backend.core import i18n
from tests.conftest import TEST_BOOT_SECRET

ROOT = Path(__file__).resolve().parent.parent
ARABIC = re.compile(r"[؀-ۿ]")


def test_ui_catalogs_have_identical_keys_and_full_english():
    ar = json.loads((ROOT / "frontend/src/i18n/ar.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "frontend/src/i18n/en.json").read_text(encoding="utf-8"))
    assert list(ar) == list(en)
    assert [k for k, v in en.items() if not v.strip()] == []
    assert [k for k, v in en.items() if ARABIC.search(v)] == []


def test_every_backend_arabic_message_has_english():
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools/i18n_extract.py"), "--check"],
        capture_output=True,
        text=True,
    )
    bad = [ln for ln in r.stdout.splitlines() if not ln.startswith("STALE")]
    assert r.returncode == 0 and bad == [], r.stdout


def test_templates_keep_placeholders():
    cat = json.loads(i18n.CATALOG_PATH.read_text(encoding="utf-8"))
    for ar, en in cat["templates"].items():
        assert sorted(re.findall(r"\{\d+\}", ar)) == sorted(re.findall(r"\{\d+\}", en)), ar


def test_translate_exact_template_and_passthrough():
    assert i18n.translate("الفلاشة المحددة غير متصلة. صِلها ثم أعد المحاولة.", "en") != (
        "الفلاشة المحددة غير متصلة. صِلها ثم أعد المحاولة."
    )
    assert i18n.translate("نص غير معروف", "en") == "نص غير معروف"
    assert i18n.translate("أي شيء", "ar") == "أي شيء"
    cat = json.loads(i18n.CATALOG_PATH.read_text(encoding="utf-8"))
    ar_tpl, en_tpl = next((a, e) for a, e in cat["templates"].items() if "{0}" in a)
    filled = ar_tpl.replace("{0}", "42").replace("{1}", "7").replace("{2}", "9")
    out = i18n.translate(filled, "en")
    assert not ARABIC.search(out.replace("42", "")) or out != filled
    assert "42" in out


def test_only_message_keys_translated_not_user_data():
    msg = "فرق الوردية يحتاج سبباً إلزامياً"
    data = {"detail": msg, "name": msg, "items": [{"detail": msg, "title": msg}]}
    out = i18n.translate_payload(data, "en")
    assert out["detail"] != msg and out["items"][0]["detail"] != msg
    assert out["name"] == msg and out["items"][0]["title"] == msg


@pytest.mark.django_db
def test_api_messages_follow_user_language(base):

    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    assert (
        c.post(
            "/api/auth/login/",
            {"username": "owner", "password": "pw-owner"},
            content_type="application/json",
        ).status_code
        == 200
    )
    r = c.post(
        "/api/sales/",
        {"lines": [], "payments": []},
        content_type="application/json",
        headers={"Idempotency-Key": "k1"},
    )
    assert r.status_code == 422 and ARABIC.search(r.json()["detail"])
    me = c.patch(
        "/api/auth/me/", {"language": "en", "theme": "dark"}, content_type="application/json"
    )
    assert me.status_code == 200 and me.json()["user"]["theme"] == "dark"
    r = c.post(
        "/api/sales/",
        {"lines": [], "payments": []},
        content_type="application/json",
        headers={"Idempotency-Key": "k2"},
    )
    assert r.status_code == 422 and not ARABIC.search(r.json()["detail"]), r.json()
    bad = c.patch("/api/auth/me/", {"language": "fr"}, content_type="application/json")
    assert bad.status_code == 422 and bad.json()["detail"] == "Language must be ar or en"
