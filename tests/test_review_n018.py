"""N-018 (إعادة المراجعة الثالثة لبوابة 5). كُتبت لتفشل قبل الإصلاح (خطة المراجعة، القسم 6).

5-S1 الاسترداد عند التشغيل لا يحذف المجلد الجانبي إن تخطّى منه شيئاً؛ 5-S2 فشل الاسترداد أو
قاعدة غائبة مع العلامة يوقف التشغيل برسالة بدل قاعدة فارغة؛ 5-S3 اسم المجلد الجانبي من العلامة
يُقبل بصيغته فقط؛ 5-S4 تلف بنية ZIP «ملف تالف» لا 500؛ 5-S5 القتل بعد وضع القاعدة الجديدة
يُرجَع عنه، رسالة رفض النسخ قصيرة، لا `media/media`، وعلامات قراءة بـInfinity أو حرف بديل.
"""

import errno
import json
import os
import shutil
import sqlite3
import struct
import zipfile
from pathlib import Path

import pytest
from django.test import Client

from backend.backup import reader, restore
from backend.backup.errors import BackupError, CorruptArchiveError
from backend.backup.models import RestoreEvent
from backend.core import runtime, upgrade
from backend.platform import paths
from tests.conftest import TEST_BOOT_SECRET
from tests.test_backup import PHRASE, _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

LIVE_ROWS = [("a", 4500), ("b", 1500), ("c", 999)]
BACKUP_ROWS = [("a", 4500), ("b", 1500)]


def _client(login: bool = False) -> Client:
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    if login:  # وضع المدير بعد الإعداد للمالك أو المدير
        r = c.post(
            "/api/auth/login/",
            {"username": "owner", "password": "pw-owner"},
            content_type="application/json",
        )
        assert r.status_code == 200, r.content
    return c


def _move_all_aside(data: Path, aside: Path, stage: str | None = None) -> None:
    """يحاكي قتل العملية بعد التنحية (وقبل الوضع): كل الحالة السابقة في المجلد الجانبي."""
    aside.mkdir()
    for name in ("store.db", "store.db-wal", "store.db-shm", "settings.json", "media"):
        src = data / name
        if src.exists():
            os.rename(src, aside / name)
    marker = {"aside": aside.name, "started": "20260101-000000"}
    if stage:
        marker["stage"] = stage
    (data / restore.IN_PROGRESS).write_text(json.dumps(marker), encoding="utf-8")


# ---------- 5-S1: لا حذف للمجلد الجانبي إن تُخطّي منه شيء ----------


def test_recovery_keeps_side_folder_when_a_destination_already_exists(live_store):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_all_aside(data, aside)
    # أثناء النافذة أُنشئ settings.json جديد (وجهته موجودة فيُتخطّى القديم)
    (data / "settings.json").write_text('{"printer_id": "new"}', encoding="utf-8")
    outcome = restore.recover_interrupted()
    assert outcome.startswith("rolled_back")
    assert _rows(data / "store.db") == LIVE_ROWS
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    # الإعدادات القديمة لم تُحذف: ما زالت في المجلد الجانبي المُبقى للمراجعة
    assert (aside / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert not (data / restore.IN_PROGRESS).exists()


def test_recovery_restores_media_over_an_empty_recreated_folder(live_store):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_all_aside(data, aside)
    paths.media_dir()  # طلب للشعار أثناء النافذة أعاد إنشاء media/ فارغاً
    assert (data / "media").is_dir() and not any((data / "media").iterdir())
    assert restore.recover_interrupted() == "rolled_back"
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    assert (data / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert _rows(data / "store.db") == LIVE_ROWS
    assert not aside.exists() and not (data / restore.IN_PROGRESS).exists()


# ---------- 5-S2: لا قاعدة فارغة فوق استعادة مقطوعة ----------


def test_marker_without_database_stops_startup_instead_of_fresh_install(live_store):
    data = live_store["data"]
    (data / "store.db").unlink()
    (data / restore.IN_PROGRESS).write_text(
        json.dumps({"aside": ".restore-previous-20260101-000000"}), encoding="utf-8"
    )
    with pytest.raises(upgrade.UpgradeError, match="استعادة"):
        upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert (data / restore.IN_PROGRESS).exists()  # لا تُحذف بصمت
    assert not (data / "store.db").exists()  # ولا تُنشأ قاعدة فارغة


def test_recovery_failure_stops_startup_and_keeps_everything(live_store, monkeypatch):
    data = live_store["data"]
    aside = data / ".restore-previous-20260101-000000"
    _move_all_aside(data, aside)
    real_rename = os.rename

    def locked(src, dst, *a, **kw):
        if Path(src).name == "store.db":
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", locked)
    with pytest.raises(upgrade.UpgradeError):
        upgrade.migrate_with_safety(lambda: None, "9.9.9")
    assert (data / restore.IN_PROGRESS).exists()
    assert _rows(aside / "store.db") == LIVE_ROWS  # القديمة في مكانها للمحاولة التالية
    assert not (data / "store.db").exists()
    monkeypatch.setattr(restore.os, "rename", real_rename)  # زال القفل في التشغيل التالي
    assert restore.recover_interrupted() == "rolled_back"
    assert _rows(data / "store.db") == LIVE_ROWS


# ---------- 5-S3: اسم المجلد الجانبي بصيغته فقط ----------


@pytest.mark.parametrize("bad", ["..", ".", "/", "../..", "store.db", ".restore-previous-x"])
def test_side_folder_name_from_marker_is_validated(live_store, bad):
    data = live_store["data"]
    outer = data.parent
    (outer / "store.db").write_bytes(b"neighbour")  # لو قُبل ".." صار الأب مجلداً جانبياً
    (outer / "keep.txt").write_text("x")
    (data / "store.db").unlink()
    (data / restore.IN_PROGRESS).write_text(json.dumps({"aside": bad}), encoding="utf-8")
    with pytest.raises(BackupError):
        restore.recover_interrupted()
    assert (outer / "keep.txt").exists() and (outer / "store.db").read_bytes() == b"neighbour"
    assert data.is_dir() and (data / "settings.json").exists()
    assert not (data / "store.db").exists() and (data / restore.IN_PROGRESS).exists()


# ---------- 5-S4: تلف بنية ZIP ----------


def _local_header_data_offset(path: Path, name: str) -> int:
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo(name)
    raw = path.read_bytes()
    h = info.header_offset
    n, m = struct.unpack("<HH", raw[h + 26 : h + 30])
    return h + 30 + n + m


def _patch(path: Path, offset: int, value: bytes) -> None:
    raw = bytearray(path.read_bytes())
    raw[offset : offset + len(value)] = value
    path.write_bytes(bytes(raw))


def _central_entry_offset(path: Path, name: str) -> int:
    raw = path.read_bytes()
    pos = 0
    while True:
        pos = raw.find(b"PK\x01\x02", pos)
        assert pos >= 0
        n = struct.unpack("<H", raw[pos + 28 : pos + 30])[0]
        if raw[pos + 46 : pos + 46 + n] == name.encode():
            return pos
        pos += 4


def _flip_data_byte(path, name):
    off = _local_header_data_offset(path, name)
    _patch(path, off + 3, bytes([path.read_bytes()[off + 3] ^ 0x5A]))  # CRC يفشل في القراءة


def _set_encrypted_flag(path, name):
    pos = _central_entry_offset(path, name)
    _patch(path, pos + 8, struct.pack("<H", 1))  # bit 0: مشفّر → RuntimeError


def _set_unknown_compression(path, name):
    pos = _central_entry_offset(path, name)
    _patch(path, pos + 10, struct.pack("<H", 99))  # طريقة غير مدعومة → NotImplementedError


def _corrupt_deflate(path, name):
    with zipfile.ZipFile(path) as zf:
        members = {n: zf.read(n) for n in zf.namelist()}
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for n, data in members.items():
            zf.writestr(n, data)
    off = _local_header_data_offset(path, name)
    _patch(path, off + 2, b"\xff\xff\xff\xff")  # deflate معطوب → zlib.error


CORRUPTIONS = [
    (_flip_data_byte, "manifest.json"),
    (_flip_data_byte, "payload.bin"),
    (_set_encrypted_flag, "manifest.json"),
    (_set_encrypted_flag, "payload.bin"),
    (_set_unknown_compression, "manifest.json"),
    (_set_unknown_compression, "payload.bin"),
    (_corrupt_deflate, "manifest.json"),
    (_corrupt_deflate, "payload.bin"),
]


@pytest.mark.parametrize("corrupt,member", CORRUPTIONS)
def test_structurally_corrupt_zip_is_a_corrupt_archive_everywhere(live_store, corrupt, member):
    path = live_store["archive"]
    corrupt(path, member)
    if member == "manifest.json":
        with pytest.raises(CorruptArchiveError):
            restore.inspect(path)
    else:
        try:
            restore.inspect(path)  # يقرأ manifest وحده؛ تلف الحمولة يظهر عند الفك
        except CorruptArchiveError:
            pass
    with pytest.raises(CorruptArchiveError):
        restore.extract(path, live_store["key"], live_store["data"] / "stg")
    with pytest.raises(CorruptArchiveError):
        restore.restore_live(path, live_store["key"])
    assert _rows(live_store["data"] / "store.db") == LIVE_ROWS
    assert runtime.accepting_writes() and RestoreEvent.objects.count() == 0
    c = _client(login=True)
    r = c.post("/api/backup/inspect/", {"path": str(path)}, content_type="application/json")
    assert r.status_code in (200, 422), r.content  # لا 500 بأي حال
    if member == "manifest.json":
        assert r.status_code == 422 and r.json()["error"] == "invalid_file"
    r = c.post(
        "/api/reader/open/", {"path": str(path), "phrase": PHRASE}, content_type="application/json"
    )
    assert r.status_code == 422 and r.json()["error"] == "backup_error", r.content


# ---------- 5-S5 (أ): القتل بعد وضع القاعدة الجديدة وقبل الإعدادات والوسائط ----------


def test_kill_after_placing_the_new_database_is_rolled_back_at_startup(live_store, monkeypatch):
    data = live_store["data"]

    class Killed(BaseException):
        pass

    real_replace = os.replace

    def kill_after_db(src, dst, *a, **kw):
        real_replace(src, dst, *a, **kw)
        if Path(dst) == paths.db_path():
            raise Killed()  # انقطاع التيار لحظة وضع القاعدة الجديدة

    monkeypatch.setattr(restore.os, "replace", kill_after_db)
    with pytest.raises(Killed):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(restore.os, "replace", real_replace)
    runtime.resume_writes()  # «التشغيل التالي»
    assert _rows(data / "store.db") == BACKUP_ROWS  # الجديدة وُضعت دون إعداداتها ووسائطها
    assert not (data / "settings.json").exists() and not (data / "media").exists()
    asides = list(data.glob(".restore-previous-*"))
    assert len(asides) == 1 and (data / restore.IN_PROGRESS).exists()
    # التشغيل التالي: الاستعادة لم تكتمل → تعود الحالة السابقة كاملة، والنسخة تُستعاد من جديد
    assert restore.recover_interrupted() == "rolled_back"
    assert _rows(data / "store.db") == LIVE_ROWS
    assert (data / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    assert not asides[0].exists() and not (data / restore.IN_PROGRESS).exists()
    assert not (data / ".restore-staging").exists()


# ---------- 5-S5 (ب): رسالة رفض النسخ قصيرة ----------


def test_refused_copy_message_stays_short_with_many_media_files(live_store, monkeypatch):
    data = live_store["data"]
    for i in range(40):
        (data / "media" / f"sub{i % 4}").mkdir(exist_ok=True)
        (data / "media" / f"sub{i % 4}" / f"file-{i:03}.png").write_bytes(b"x" * 10)
    real_rename = os.rename

    def locked_media(src, dst, *a, **kw):
        if Path(src).name == "media" and ".restore-previous" in str(dst):
            raise PermissionError(errno.EACCES, "Access is denied")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "rename", locked_media)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة") as info:
        restore.restore_live(live_store["archive"], live_store["key"])
    assert len(str(info.value)) < 600, len(str(info.value))
    assert len(list((data / "media").rglob("*.png"))) == 41
    assert _rows(data / "store.db") == LIVE_ROWS and runtime.accepting_writes()


# ---------- 5-S5 (ج): media/ أُعيد إنشاؤه أثناء النافذة ----------


def test_media_recreated_during_switch_does_not_nest_the_new_media(live_store, monkeypatch):
    data = live_store["data"]
    real_replace = os.replace

    def recreate_media(src, dst, *a, **kw):
        real_replace(src, dst, *a, **kw)
        if Path(dst) == paths.db_path():
            paths.media_dir()  # طلب للشعار بين وضع القاعدة ووضع الوسائط
            assert (data / "media").is_dir()

    monkeypatch.setattr(restore.os, "replace", recreate_media)
    event = restore.restore_live(live_store["archive"], live_store["key"])
    assert event.result == "restored"
    assert (data / "media" / "logo.png").read_bytes() == b"\x89PNG-logo"
    assert (data / "media" / "sounds" / "beep.wav").read_bytes() == b"RIFF-beep"
    assert not (data / "media" / "media").exists()
    assert not list(data.glob(".restore-previous-*")) and not (data / restore.IN_PROGRESS).exists()


# ---------- 5-S5 (د): علامات قراءة بـInfinity أو حرف بديل ----------


def test_newer_imports_ignores_infinity_and_lone_surrogate_markers(
    base, live_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    m = restore.inspect(Path(art.path))
    sid = m.store_id
    raws = [
        f'{{"backup_id": "{"1" * 32}", "store_id": "{sid}", "last_sequence": Infinity, "created_at": "2099"}}',
        f'{{"backup_id": "{"2" * 32}", "store_id": "{sid}", "last_sequence": NaN, "created_at": "2099"}}',
        f'{{"backup_id": "{"3" * 32}", "store_id": "{sid}", "last_sequence": 900, "created_at": "\\ud800"}}',
        f'{{"backup_id": "{"4" * 32}", "store_id": "{sid}", "last_sequence": 1e400, "created_at": "2099"}}',
        f'{{"backup_id": "{"5" * 32}", "store_id": "{sid}", "last_sequence": 900, "created_at": "2099"}}',
    ]
    for i, raw in enumerate(raws, start=1):
        root = reader.reader_root(f"{i}" * 32)
        (root / "store.db").write_bytes(b"x")
        (root / reader.MARKER).write_text(raw, encoding="utf-8")
    found = reader.newer_imports(m)
    assert [f["backup_id"] for f in found] == ["5" * 32]
    json.dumps(found).encode("utf-8")  # قابل للإرسال في رد API
    r = _client(login=True).post(
        "/api/reader/open/",
        {"path": art.path, "phrase": PHRASE},
        content_type="application/json",
    )
    assert r.status_code == 409 and r.json()["error"] == "older_backup", r.content


# ---------- بعد كل ما سبق: الاسترداد لا يلمس شيئاً حين لا علامة ----------


def test_recovery_without_marker_is_a_no_op(live_store):
    data = live_store["data"]
    (data / ".restore-previous-20260101-000000").mkdir()
    assert restore.recover_interrupted() == "clean"
    assert _rows(data / "store.db") == LIVE_ROWS
    assert (data / ".restore-previous-20260101-000000").exists()  # لا علامة → لا يُمس
    conn = sqlite3.connect(data / "store.db")
    conn.close()
    shutil.rmtree(data / ".restore-previous-20260101-000000")
