"""المرحلة 6: الترخيص الموقّع Ed25519 — الحالات، التثبيت للمالك، والبيع لا يتوقف أبداً."""

import base64
import datetime as dt
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import Client

from backend.api.auth import set_pin
from backend.licensing import license as L
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET


@pytest.fixture
def keypair(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key_file = tmp_path / "public_key.txt"
    key_file.write_text(base64.b64encode(pub).decode())
    monkeypatch.setattr(L, "KEY_FILE", key_file)
    L.license_path().unlink(missing_ok=True)
    yield key
    L.license_path().unlink(missing_ok=True)


def _sign(key, **over) -> bytes:
    payload = {
        "license_id": "L-1",
        "customer": "مصعب",
        "store_name": "بقالة الاختبار",
        "edition": "standard",
        "issued_at": "2026-11-01",
        "support_until": "2027-11-01",
        **over,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    sig = key.sign(L.canonical(payload))
    doc = {"format": L.FORMAT, "payload": payload, "signature": base64.b64encode(sig).decode()}
    return json.dumps(doc, ensure_ascii=False).encode()


def test_states(keypair):
    today = dt.date(2026, 12, 1)
    assert L.evaluate(None, today).state == L.MISSING
    assert L.evaluate(_sign(keypair), today).state == L.VALID
    assert L.evaluate(_sign(keypair, support_until="2026-11-15"), today).state == L.SUPPORT_EXPIRED
    other = _sign(keypair, installation_id="someone-else")
    assert L.evaluate(other, today).state == L.OTHER_INSTALLATION
    mine = _sign(keypair, installation_id=L.installation_id())
    assert L.evaluate(mine, today).state == L.VALID


def test_forged_tampered_and_garbage_are_invalid(keypair):
    good = json.loads(_sign(keypair))
    good["payload"]["support_until"] = "2099-01-01"  # تعديل بعد التوقيع
    assert L.evaluate(json.dumps(good).encode()).state == L.INVALID
    forged = _sign(Ed25519PrivateKey.generate())  # موقّع بمفتاح آخر
    assert L.evaluate(forged).state == L.INVALID
    for junk in (b"", b"{}", b"not json", b'{"format":"raf-license/1"}', b"x" * 20000):
        assert L.evaluate(junk).state == L.INVALID


def test_unconfigured_key_never_validates(tmp_path, monkeypatch):
    f = tmp_path / "k.txt"
    f.write_text("UNSET")
    monkeypatch.setattr(L, "KEY_FILE", f)
    assert L.evaluate(b"anything").state == L.NOT_CONFIGURED


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


@pytest.mark.django_db
def test_install_api_owner_only_and_rejects_bad(base, keypair):
    set_pin(base["users"]["cashier"], "1111")
    base["users"]["cashier"].save()
    owner = _client("owner", password="pw-owner")
    cashier = _client("cashier", pin="1111")
    assert cashier.get("/api/license/").json()["state"] == L.MISSING
    body = {"content": _sign(keypair).decode()}
    assert cashier.post("/api/license/", body, content_type="application/json").status_code == 403
    bad = {"content": _sign(Ed25519PrivateKey.generate()).decode()}
    r = owner.post("/api/license/", bad, content_type="application/json")
    assert r.status_code == 422 and not L.license_path().exists()
    r = owner.post("/api/license/", body, content_type="application/json")
    assert r.status_code == 201 and r.json()["state"] == L.VALID
    assert r.json()["sales_blocked"] is False
    assert owner.get("/api/license/").json()["license_id"] == "L-1"


@pytest.mark.django_db
@pytest.mark.parametrize("license_bytes", [None, b"corrupted!!", "forged"])
def test_gate_bad_or_missing_license_never_stops_selling(base, keypair, license_bytes):
    if license_bytes == "forged":
        license_bytes = _sign(Ed25519PrivateKey.generate())
    if license_bytes is not None:
        L.license_path().write_bytes(license_bytes)
    assert L.current().state in (L.MISSING, L.INVALID)
    owner = _client("owner", password="pw-owner")
    posting.post_opening_stock(base["users"]["owner"], base["sugar"].id, 5_000, 1_000_000, "op")
    assert (
        owner.post(
            "/api/shift/open/",
            {"opening_cash": 0},
            content_type="application/json",
            headers={"Idempotency-Key": "sh"},
        ).status_code
        == 201
    )
    r = owner.post(
        "/api/sales/",
        {
            "lines": [{"product_id": str(base["sugar"].id), "qty_milli": 1_000}],
            "payments": [{"method": "cash", "amount": 1_500}],
        },
        content_type="application/json",
        headers={"Idempotency-Key": "s1"},
    )
    assert r.status_code == 201, r.json()


def test_owner_tool_signs_licenses_the_app_accepts(tmp_path, monkeypatch, keypair):
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    key_dir = tmp_path / "private"
    pub_file = tmp_path / "pub.txt"
    script = (
        "import sys, runpy; from backend.licensing import license as L; "
        f"L.KEY_FILE = __import__('pathlib').Path({str(pub_file)!r}); "
        "sys.modules['backend.licensing.license'] = L; "
        "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )
    tool = str(root / "tools/license_tool.py")
    subprocess.run(
        [sys.executable, "-c", script, tool, "keygen", "--out", str(key_dir)],
        check=True,
        cwd=root,
        capture_output=True,
    )
    out = tmp_path / "s.raflicense"
    subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            tool,
            "sign",
            "--key",
            str(key_dir / "raf-license-private.pem"),
            "--customer",
            "c",
            "--store",
            "s",
            "--support-until",
            "2099-01-01",
            "--out",
            str(out),
        ],
        check=True,
        cwd=root,
        capture_output=True,
    )
    monkeypatch.setattr(L, "KEY_FILE", pub_file)
    assert L.evaluate(out.read_bytes()).state == L.VALID
    refuse = subprocess.run(
        [sys.executable, "-c", script, tool, "keygen", "--out", str(root / "tmp-keys")],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert refuse.returncode != 0 and not (root / "tmp-keys" / "raf-license-private.pem").exists()
    (root / "tmp-keys").rmdir() if (root / "tmp-keys").exists() else None
