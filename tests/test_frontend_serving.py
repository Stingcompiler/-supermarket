"""الوحدة 1.9: Django يخدم الواجهة المبنية (frontend/dist) دون أي طلب خارجي."""

import re

import pytest
from django.conf import settings

pytestmark = pytest.mark.django_db

INDEX = settings.FRONTEND_DIST / "index.html"


@pytest.fixture(autouse=True)
def require_build():
    assert INDEX.is_file(), "الواجهة غير مبنية: شغّل `npm run build` داخل frontend/ أولاً"


def test_root_serves_index_with_signature(booted_client):
    resp = booted_client.get("/")
    assert resp.status_code == 200
    html = b"".join(resp.streaming_content).decode()
    assert "مدعوم من ستينج سيستم" in html
    assert 'dir="rtl"' in html


def test_index_has_no_external_requests():
    html = INDEX.read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)=["\']([^"\']+)', html)
    assert refs, "توقعنا مراجع لملفات الواجهة"
    for ref in refs:
        assert ref.startswith("/") and not ref.startswith("//"), ref


def test_built_assets_have_no_external_urls():
    for asset in (settings.FRONTEND_DIST / "assets").glob("*.css"):
        text = asset.read_text(encoding="utf-8")
        assert not re.search(r"url\((['\"]?)(https?:)?//", text), asset.name


def test_assets_served(booted_client):
    asset = next((settings.FRONTEND_DIST / "assets").glob("*.js"))
    resp = booted_client.get(f"/assets/{asset.name}")
    assert resp.status_code == 200


def test_assets_path_traversal_blocked(booted_client):
    for url in ("/assets/../index.html", "/assets/..%2F..%2FVERSION", "/assets/%2e%2e/index.html"):
        resp = booted_client.get(url)
        assert 400 <= resp.status_code < 500, url
