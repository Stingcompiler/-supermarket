"""الوحدة 1.11: زر الفاتورة التجريبية عبر API على بديل file."""

import pytest
from django.test import Client

from backend.platform import printing

pytestmark = pytest.mark.django_db


@pytest.fixture
def file_printer(tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_PRINT_FILE_DIR", str(tmp_path))
    return tmp_path


def _post(client, body):
    return client.post("/api/print-test/", body, content_type="application/json")


def test_lists_file_printer(booted_client, file_printer):
    ids = [p["id"] for p in booted_client.get("/api/printers/").json()]
    assert f"file:{file_printer}" in ids


@pytest.mark.parametrize("mm", [58, 80])
def test_print_writes_escpos_file(booted_client, file_printer, mm):
    resp = _post(booted_client, {"printer_id": f"file:{file_printer}", "paper_mm": mm})
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["ok"] is True
    data = open(body["detail"], "rb").read()
    assert data.startswith(b"\x1b@") and b"\x1dv0" in data


def test_unknown_printer_rejected(booted_client, file_printer, tmp_path_factory):
    other = tmp_path_factory.mktemp("elsewhere")
    resp = _post(booted_client, {"printer_id": f"file:{other}", "paper_mm": 58})
    assert resp.status_code == 400
    assert not any(other.iterdir())


def test_invalid_paper_rejected(booted_client, file_printer):
    resp = _post(booted_client, {"printer_id": f"file:{file_printer}", "paper_mm": 72})
    assert resp.status_code == 400


def test_printer_failure_reported_truthfully(booted_client, file_printer, monkeypatch):
    def boom(printer_id, data, **kw):
        raise printing.PrintError("الطابعة غير متصلة")

    monkeypatch.setattr(printing, "send_raw", boom)
    resp = _post(booted_client, {"printer_id": f"file:{file_printer}", "paper_mm": 80})
    assert resp.status_code == 502
    assert resp.json() == {"ok": False, "detail": "الطابعة غير متصلة"}


def test_csrf_enforced_on_write(file_printer):
    from tests.conftest import TEST_BOOT_SECRET

    client = Client(enforce_csrf_checks=True)
    client.get("/", {"boot": TEST_BOOT_SECRET})
    resp = _post(client, {"printer_id": f"file:{file_printer}", "paper_mm": 58})
    assert resp.status_code == 403
    token = client.cookies["csrftoken"].value if "csrftoken" in client.cookies else None
    if token is None:
        client.get("/")  # يضع كوكي CSRF عند تحميل الواجهة
        token = client.cookies["csrftoken"].value
    resp = client.post(
        "/api/print-test/",
        {"printer_id": f"file:{file_printer}", "paper_mm": 58},
        content_type="application/json",
        headers={"X-CSRFToken": token},
    )
    assert resp.status_code == 200
