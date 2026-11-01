"""2أ.6: النسخ والاستعادة ووضع المدير."""

import io
import json
import os
import sqlite3
import tarfile
import zipfile
from pathlib import Path

import pytest
import zstandard

from backend.backup import archive, crypto, phrase, reader, restore
from backend.backup.errors import BackupError, CorruptArchiveError, WrongKeyError
from backend.backup.manifest import Manifest
from backend.backup.models import BackupJob, JobStatus
from backend.platform import secrets as secret_store

pytestmark = pytest.mark.django_db

PHRASE = "abandon ability able about above absent absorb abstract absurd abuse access accident"


# ---------- العبارة والمفتاح ----------


def test_phrase_generation_and_normalisation():
    p = phrase.generate()
    assert phrase.is_valid(p) and len(p.split()) == 12
    assert phrase.normalize("  Abandon   ABILITY\table ") == "abandon ability able"
    assert not phrase.is_valid("abandon " * 11 + "zzzz")
    assert len(set(phrase.generate() for _ in range(5))) == 5


def test_key_derivation_deterministic_and_salted():
    salt = b"\x01" * 16
    k1 = crypto.derive_key(PHRASE, salt)
    assert k1 == crypto.derive_key(PHRASE.upper() + "  ", salt) and len(k1) == 32
    assert k1 != crypto.derive_key(PHRASE, b"\x02" * 16)
    assert k1 != crypto.derive_key(PHRASE.replace("abuse", "access"), salt)


def test_encrypt_decrypt_and_tamper():
    key = os.urandom(32)
    nonce, ct = crypto.encrypt(key, b"hello", b"aad")
    assert crypto.decrypt(key, nonce, ct, b"aad") == b"hello"
    with pytest.raises(WrongKeyError):
        crypto.decrypt(os.urandom(32), nonce, ct, b"aad")
    with pytest.raises(WrongKeyError):
        crypto.decrypt(key, nonce, ct, b"other-aad")
    bad = bytearray(ct)
    bad[0] ^= 1
    with pytest.raises(WrongKeyError):
        crypto.decrypt(key, nonce, bytes(bad), b"aad")


def test_device_key_store_roundtrip(base):
    secret_store.use_memory_backend()
    sid = base["store"].id
    assert crypto.load_device_key(sid) is None
    key = os.urandom(32)
    crypto.store_device_key(sid, key)
    assert crypto.load_device_key(sid) == key
    crypto.forget_device_key(sid)
    assert crypto.load_device_key(sid) is None


# ---------- قاعدة ملف للاختبار ----------


@pytest.fixture
def live_db(tmp_path):
    """قاعدة SQLite حقيقية بمخطط مصغّر وبيانات معلومة، وملف إعدادات ووسائط."""
    data = tmp_path / "data"
    data.mkdir()
    db = data / "store.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE core_sequence (scope TEXT PRIMARY KEY, last INTEGER);
        INSERT INTO core_sequence VALUES ('global', 42);
        CREATE TABLE sales_sale (id TEXT PRIMARY KEY, total INTEGER);
        INSERT INTO sales_sale VALUES ('a', 4500), ('b', 1500);
        CREATE TABLE backup_import_record (
            id char(32) PRIMARY KEY, backup_id char(32) UNIQUE, path TEXT,
            backup_created_at TEXT, last_sequence INTEGER, imported_at TEXT);
        """
    )
    conn.commit()
    conn.close()
    (data / "settings.json").write_text('{"lang": "ar"}', encoding="utf-8")
    (data / "media" / "sounds").mkdir(parents=True)
    (data / "media" / "logo.png").write_bytes(b"\x89PNG-logo")
    (data / "media" / "sounds" / "beep.wav").write_bytes(b"RIFF-beep")
    return data


def _make(base, live_db, dest, key=None, **kw):
    key = key or crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    return archive.create_backup(
        dest,
        key,
        store=base["store"],
        trigger="manual",
        actor=base["users"]["owner"],
        db_path=live_db / "store.db",
        settings_path=live_db / "settings.json",
        media_dir=live_db / "media",
        **kw,
    )


def _rows(db):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT id, total FROM sales_sale ORDER BY id").fetchall()
    finally:
        conn.close()


# ---------- الإنشاء والاستعادة ----------


def test_create_inspect_restore_roundtrip(base, live_db, tmp_path):
    dest = tmp_path / "usb"
    art = _make(base, live_db, dest)
    path = Path(art.path)
    assert path.suffix == ".rafbackup" and path.parent == dest and not list(dest.glob(".*.part"))
    job = BackupJob.objects.get()
    assert job.status == JobStatus.SUCCEEDED and art.last_sequence == 42
    with zipfile.ZipFile(path) as zf:
        assert sorted(zf.namelist()) == ["manifest.json", "payload.bin"]
        raw = zf.read("manifest.json")
    assert b"sales_sale" not in raw  # لا بيانات في الجزء غير المشفر
    m = restore.inspect(path)
    assert m.store_id == str(base["store"].id) and m.last_sequence == 42
    assert {f["path"] for f in m.files} == {
        "store.db",
        "settings.json",
        "media/logo.png",
        "media/sounds/beep.wav",
    }

    key = restore.key_from_phrase(m, PHRASE)
    target = tmp_path / "restored"
    restore.restore_to(path, key, target)
    assert _rows(target / "store.db") == [("a", 4500), ("b", 1500)]
    assert json.loads((target / "settings.json").read_text()) == {"lang": "ar"}
    assert (target / "media" / "sounds" / "beep.wav").read_bytes() == b"RIFF-beep"
    assert not (target / ".restore-staging").exists()


def test_wrong_phrase_rejected_without_writing(base, live_db, tmp_path):
    art = _make(base, live_db, tmp_path / "usb")
    m = restore.inspect(Path(art.path))
    target = tmp_path / "restored"
    with pytest.raises(WrongKeyError):
        restore.restore_to(
            Path(art.path), restore.key_from_phrase(m, PHRASE.replace("abuse", "zoo")), target
        )
    assert not (target / "store.db").exists()


def test_tampered_payload_and_manifest_rejected(base, live_db, tmp_path):
    art = _make(base, live_db, tmp_path / "usb")
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    src = Path(art.path)
    with zipfile.ZipFile(src) as zf:
        manifest, payload = zf.read("manifest.json"), bytearray(zf.read("payload.bin"))

    payload[len(payload) // 2] ^= 0xFF
    bad1 = tmp_path / "bad1.rafbackup"
    with zipfile.ZipFile(bad1, "w") as zf:
        zf.writestr("manifest.json", manifest)
        zf.writestr("payload.bin", bytes(payload))
    with pytest.raises(CorruptArchiveError):
        restore.extract(bad1, key, tmp_path / "s1")

    # تعديل manifest (التاريخ) مع إصلاح البصمة: وسم GCM يرفض لأن AAD تغيّر
    data = json.loads(manifest)
    data["created_at"] = "2001-01-01T00:00:00+00:00"
    bad2 = tmp_path / "bad2.rafbackup"
    with zipfile.ZipFile(bad2, "w") as zf:
        zf.writestr("manifest.json", json.dumps(data))
        with zipfile.ZipFile(src) as orig:
            zf.writestr("payload.bin", orig.read("payload.bin"))
    with pytest.raises(WrongKeyError):
        restore.extract(bad2, key, tmp_path / "s2")

    with pytest.raises(CorruptArchiveError):
        restore.inspect(tmp_path / "nonexistent.rafbackup")
    junk = tmp_path / "junk.rafbackup"
    with zipfile.ZipFile(junk, "w") as zf:
        zf.writestr("manifest.json", manifest)
        zf.writestr("payload.bin", b"x")
        zf.writestr("extra.txt", b"x")
    with pytest.raises(CorruptArchiveError):
        restore.inspect(junk)


def _forge(base, tmp_path, members):
    """يبني أرشيفاً صالح التشفير بحمولة tar خبيثة."""
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    buf = io.BytesIO()
    files = []
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = data
                tar.addfile(info)
                continue
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            import hashlib

            files.append(
                {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            )
    compressed = zstandard.ZstdCompressor().compress(buf.getvalue())
    import hashlib
    import uuid

    m = Manifest(
        store_id=str(base["store"].id),
        store_name="x",
        backup_id=str(uuid.uuid4()),
        created_at="2026-11-02T00:00:00+00:00",
        app_version="0.1.0",
        schema_version=1,
        last_sequence=1,
        run_id="r",
        kdf={**crypto.KDF_PARAMS, "salt": bytes(base["store"].kdf_salt).hex()},
        cipher="aes-256-gcm",
        nonce="",
        payload_sha256="",
        payload_size=0,
        compression="zstd",
        files=files,
    )
    nonce, ct = crypto.encrypt(key, compressed, m.aad())
    m.nonce, m.payload_sha256, m.payload_size = nonce.hex(), hashlib.sha256(ct).hexdigest(), len(ct)
    path = tmp_path / "forged.rafbackup"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", m.to_json())
        zf.writestr("payload.bin", ct)
    return path, key


@pytest.mark.parametrize(
    "members",
    [
        [("store.db", b"x", "file"), ("../evil.txt", b"pwned", "file")],
        [("store.db", b"x", "file"), ("/etc/evil", b"pwned", "file")],
        [("store.db", b"x", "file"), ("media/link", "/etc/passwd", "sym")],
        [("store.db", b"x", "file"), ("backend/settings.py", b"pwned", "file")],
        [("settings.json", b"{}", "file")],  # بلا قاعدة
    ],
)
def test_zip_slip_and_unexpected_members_rejected(base, tmp_path, members):
    path, key = _forge(base, tmp_path, members)
    staging = tmp_path / "staging"
    with pytest.raises(CorruptArchiveError):
        restore.extract(path, key, staging)
    assert not (tmp_path / "evil.txt").exists()
    assert not (staging / "backend").exists()


def test_disk_failure_leaves_previous_backup_intact(base, live_db, tmp_path, monkeypatch):
    dest = tmp_path / "usb"
    first = _make(base, live_db, dest)

    def boom(tmp, final):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(archive, "_finalize", boom)
    with pytest.raises(BackupError, match="space"):
        _make(base, live_db, dest)
    assert BackupJob.objects.filter(status=JobStatus.FAILED).count() == 1
    assert sorted(p.name for p in dest.iterdir()) == [Path(first.path).name]  # لا ملف جزئي
    restore.inspect(Path(first.path))  # السابقة سليمة


def test_newer_schema_refused(base, live_db, tmp_path, monkeypatch):
    art = _make(base, live_db, tmp_path / "usb")
    monkeypatch.setattr(restore, "SCHEMA_VERSION", 0)
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    with pytest.raises(BackupError, match="أحدث"):
        restore.restore_to(Path(art.path), key, tmp_path / "t")


# ---------- وضع المدير ----------


def test_reader_import_is_idempotent(base, live_db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    root, imported = reader.import_for_reader(Path(art.path), key)
    assert imported and (root / "store.db").is_file() and (root / reader.MARKER).is_file()
    assert root.is_relative_to(tmp_path / "reader-data" / "reader")
    assert _rows(root / "store.db") == [("a", 4500), ("b", 1500)]
    conn = sqlite3.connect(root / "store.db")
    assert conn.execute("SELECT count(*) FROM backup_import_record").fetchone()[0] == 1
    conn.close()
    root2, imported2 = reader.import_for_reader(Path(art.path), key)
    assert root2 == root and not imported2
    conn = sqlite3.connect(root / "store.db")
    assert conn.execute("SELECT count(*) FROM backup_import_record").fetchone()[0] == 1
    conn.close()
