"""وضع المدير: نسخة أقدم من نسخة سبق فتحها تحذّر وتطلب تأكيداً (أمر العمل 7.4، §3.2 المرحلة 5).

التحذير (409 `older_backup`) مغطى في `test_review_n018`. هنا الشق الثاني: مع `confirm_older` يمضي
الطلب إلى الاستيراد والدخول بالنسخة الأقدم نفسها؛ وبلا تأكيد (أو بتأكيد ليس صريحاً) لا يُستورد شيء.
تبديل القاعدة نفسه (`dbswitch.enter_reader`) يُستبدل هنا بمسجّل: قاعدة الاختبار لا تُبدَّل داخل
الاختبار.
"""

import datetime as dt
import sqlite3
import uuid
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone

from backend.backup import reader, restore
from backend.core import dbswitch
from tests.conftest import TEST_BOOT_SECRET
from tests.test_backup import PHRASE, _make, live_db  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def _owner_client() -> Client:
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post(
        "/api/auth/login/",
        {"username": "owner", "password": "pw-owner"},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content
    return c


@pytest.fixture
def older_after_newer(base, live_db, tmp_path, monkeypatch):  # noqa: F811
    """نسختان من المتجر نفسه؛ الأحدث فُتحت في وضع المدير سابقاً."""
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    older = _make(base, live_db, tmp_path / "usb", now=timezone.now() - dt.timedelta(days=3))
    conn = sqlite3.connect(live_db / "store.db")
    conn.execute("UPDATE core_sequence SET last = 50")
    conn.commit()
    conn.close()
    newer = _make(base, live_db, tmp_path / "usb2", now=timezone.now())
    key = restore.key_from_phrase(restore.inspect(Path(newer.path)), PHRASE)
    reader.import_for_reader(Path(newer.path), key)
    entered: list = []
    monkeypatch.setattr(dbswitch, "enter_reader", lambda db, info: entered.append((db, info)))
    return older, newer, entered


def test_without_confirmation_nothing_is_imported(older_after_newer):
    older, newer, entered = older_after_newer
    c = _owner_client()
    for flag in (None, False, "false", 0, "yes"):
        body = {"path": older.path, "phrase": PHRASE}
        if flag is not None:
            body["confirm_older"] = flag
        r = c.post("/api/reader/open/", body, content_type="application/json")
        assert r.status_code == 409, (flag, r.content)
        assert r.json()["error"] == "older_backup"
        assert uuid.UUID(r.json()["newer"]["backup_id"]) == uuid.UUID(str(newer.backup_id))
    assert entered == []
    assert not reader.reader_root(str(older.backup_id)).joinpath("store.db").exists()


def test_confirming_opens_the_older_backup(older_after_newer):
    older, _newer, entered = older_after_newer
    c = _owner_client()
    r = c.post(
        "/api/reader/open/",
        {"path": older.path, "phrase": PHRASE, "confirm_older": True},
        content_type="application/json",
    )
    assert r.status_code == 200, r.content
    info = r.json()["reader"]
    assert uuid.UUID(info["backup_id"]) == uuid.UUID(str(older.backup_id))
    assert info["imported_now"] is True
    assert len(entered) == 1
    db, entered_info = entered[0]
    assert db == reader.reader_root(str(older.backup_id)) / "store.db" and db.is_file()
    assert uuid.UUID(str(entered_info["backup_id"])) == uuid.UUID(str(older.backup_id))
    assert r.json()["user"] is not None  # الدخول بعبارة الاسترداد = صلاحية المالك داخل النسخة


def test_confirming_with_a_wrong_phrase_still_refuses(older_after_newer):
    older, _newer, entered = older_after_newer
    c = _owner_client()
    r = c.post(
        "/api/reader/open/",
        {"path": older.path, "phrase": "not the phrase", "confirm_older": True},
        content_type="application/json",
    )
    assert 400 <= r.status_code < 500, r.content
    assert entered == []
