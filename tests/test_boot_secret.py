"""الوحدة 1.10 (داخل العملية): السر مطلوب، الجلسة تُمنح مرة، بوابة الكتابة عند الإغلاق."""

import pytest

from backend.core import runtime
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db


def test_requests_without_secret_or_session_are_403(client):
    assert client.get("/").status_code == 403
    assert client.get("/api/printers/").status_code == 403
    assert client.post("/api/print-test/", {}, content_type="application/json").status_code == 403


def test_wrong_secret_is_403(client):
    assert client.get("/", {"boot": "wrong"}).status_code == 403


def test_secret_exchanged_for_session_cookie(client):
    resp = client.get("/", {"boot": TEST_BOOT_SECRET, "lang": "ar"})
    assert resp.status_code == 302
    assert resp["Location"] == "/?lang=ar"  # السر لا يبقى في العنوان
    assert "raf_session" in resp.cookies
    assert resp.cookies["raf_session"]["httponly"]
    assert client.get("/api/printers/").status_code == 200


def test_session_from_another_run_rejected(booted_client, monkeypatch):
    monkeypatch.setattr(runtime, "RUN_ID", "another-run")
    assert booted_client.get("/api/printers/").status_code == 403


def test_no_secret_configured_fails_closed(client):
    runtime.set_boot_secret(None)
    assert client.get("/", {"boot": "anything"}).status_code == 403
    assert client.get("/health/").status_code == 200


def test_writes_refused_after_shutdown_begins(booted_client):
    runtime.stop_accepting_writes()
    resp = booted_client.post("/api/print-test/", {}, content_type="application/json")
    assert resp.status_code == 503
    assert booted_client.get("/api/printers/").status_code == 200
