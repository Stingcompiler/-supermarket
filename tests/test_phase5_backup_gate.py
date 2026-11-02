"""نقطة التبديل 5 (Fable): الاحتفاظ 7/4/3 دون حذف آخر نسخة سليمة، وفحوص الاستعادة الكاملة،
وبوابة المرحلة 5: فصل الفلاشة/امتلاء القرص أثناء النسخ، والأرشيف التالف/الخبيث لا يمس القاعدة.
"""

import datetime as dt
import errno
import hashlib
import io
import shutil
import sqlite3
import tarfile
import uuid
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest
import zstandard
from django.utils import timezone

from backend.backup import archive, crypto, restore, retention
from backend.backup.errors import BackupError, CorruptArchiveError, WrongKeyError
from backend.backup.manifest import Manifest
from backend.backup.models import BackupArtifact, BackupJob, JobStatus, RestoreEvent
from backend.core import runtime
from backend.platform import paths
from tests.test_backup import PHRASE, _make, _rows, live_db  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

UTC = dt.UTC


def _at(y, m, d, h=12):
    return dt.datetime(y, m, d, h, tzinfo=UTC)


# ---------- سياسة الاحتفاظ: التخطيط النقي ----------


def test_plan_keeps_7_daily_4_weekly_3_monthly_and_newest():
    # نسختان يومياً لمدة 120 يوماً تنتهي في 2026-11-02
    items = []
    end = _at(2026, 11, 2)
    for i in range(120):
        day = end - dt.timedelta(days=i)
        items.append((f"d{i}-a", day))
        items.append((f"d{i}-b", day - dt.timedelta(hours=3)))  # الأقدم في نفس اليوم
    keep, delete = retention.plan(items, retention.Policy(7, 4, 3))
    assert keep[0] == "d0-a"  # الأحدث دائماً
    assert all(not k.endswith("-b") for k in keep)  # من كل دلو أحدث نسخة فقط
    daily = {f"d{i}-a" for i in range(7)}
    assert daily <= set(keep)
    # أسبوعياً: أحدث نسخة في كل من آخر 4 أسابيع ISO؛ شهرياً: آخر 3 أشهر (نوفمبر، أكتوبر، سبتمبر)
    kept_dates = {dict(items)[k] for k in keep}
    months = {(d.year, d.month) for d in kept_dates}
    assert months == {(2026, 11), (2026, 10), (2026, 9)}
    weeks = {d.isocalendar()[:2] for d in kept_dates}
    assert len(weeks) >= 4
    assert len(keep) <= 7 + 4 + 3 and len(keep) + len(delete) == len(items)
    assert set(keep).isdisjoint(delete)


def test_plan_zero_policy_still_keeps_newest_and_handles_empty():
    assert retention.plan([], retention.Policy(0, 0, 0)) == ([], [])
    items = [("old", _at(2026, 1, 1)), ("new", _at(2026, 2, 1))]
    assert retention.plan(items, retention.Policy(0, 0, 0)) == (["new"], ["old"])


def test_policy_from_settings_rejects_garbage():
    p = retention.Policy.from_mapping({"daily": -1, "weekly": "x", "monthly": 1000})
    assert (p.daily, p.weekly, p.monthly) == (7, 4, 3)
    assert retention.Policy.from_mapping(None) == retention.Policy()
    assert retention.Policy.from_mapping({"daily": 2}) == retention.Policy(2, 4, 3)


# ---------- سياسة الاحتفاظ: التطبيق على القرص ----------


def _backdate(art: BackupArtifact, when):
    BackupArtifact.objects.filter(pk=art.pk).update(created_at=when)
    art.refresh_from_db()
    return art


def _aged(base, live_db, dest, now, days):
    when = now - dt.timedelta(days=days)
    return _backdate(_make(base, live_db, dest, now=when), when)


def test_apply_deletes_only_beyond_policy_and_marks_rows(base, live_db, tmp_path):
    dest = tmp_path / "usb"
    now = timezone.now()
    arts = []
    for i in range(10):
        art = _make(base, live_db, dest, now=now - dt.timedelta(days=i))
        arts.append(_backdate(art, now - dt.timedelta(days=i)))
    # نسخ يومية فقط لعشرة أيام: السياسة 3 يومية + 1 أسبوعية + 1 شهرية
    out = retention.apply(dest, retention.Policy(3, 1, 1), now=now)
    assert out["considered"] == 10 and out["skipped"] == ""
    remaining = {p.name for p in dest.iterdir()}
    kept_rows = BackupArtifact.objects.filter(deleted_at__isnull=True)
    assert {Path(a.path).name for a in kept_rows} == remaining
    assert (
        Path(arts[0].path).exists() and Path(arts[1].path).exists() and Path(arts[2].path).exists()
    )
    assert out["deleted"] == 10 - kept_rows.count() and out["deleted"] >= 5
    assert BackupArtifact.objects.filter(deleted_at__isnull=False).count() == out["deleted"]
    # إعادة التطبيق لا تحذف شيئاً جديداً
    assert retention.apply(dest, retention.Policy(3, 1, 1), now=now)["deleted"] == 0


def test_apply_never_deletes_when_no_kept_copy_verifies(base, live_db, tmp_path):
    dest = tmp_path / "usb"
    now = timezone.now()
    old = _backdate(
        _make(base, live_db, dest, now=now - dt.timedelta(days=40)), now - dt.timedelta(days=40)
    )
    new = _backdate(_make(base, live_db, dest, now=now), now)
    # الأحدث (المحفوظة بالسياسة) تالفة على القرص: لا يُحذف شيء، فالقديمة هي آخر نسخة سليمة
    Path(new.path).write_bytes(b"garbage" * 100)
    out = retention.apply(dest, retention.Policy(1, 0, 0), now=now)
    assert out["deleted"] == 0 and out["skipped"] == "no_verified_keep"
    assert Path(old.path).exists()
    restore.inspect(Path(old.path))
    assert BackupArtifact.objects.filter(deleted_at__isnull=False).count() == 0


def test_apply_ignores_missing_files_and_other_destinations(base, live_db, tmp_path):
    now = timezone.now()
    a_dir, b_dir = tmp_path / "a", tmp_path / "b"
    a_old = _backdate(
        _make(base, live_db, a_dir, now=now - dt.timedelta(days=30)), now - dt.timedelta(days=30)
    )
    _backdate(_make(base, live_db, a_dir, now=now), now)
    b_old = _backdate(
        _make(base, live_db, b_dir, now=now - dt.timedelta(days=30)), now - dt.timedelta(days=30)
    )
    gone = _backdate(
        _make(base, live_db, a_dir, now=now - dt.timedelta(days=10)), now - dt.timedelta(days=10)
    )
    Path(gone.path).unlink()  # حذفها المستخدم يدوياً
    out = retention.apply(a_dir, retention.Policy(1, 0, 0), now=now)
    assert out["missing"] == 1 and out["deleted"] == 1
    assert not Path(a_old.path).exists()
    assert Path(b_old.path).exists()  # وجهة أخرى لا تُمس
    gone.refresh_from_db()
    assert gone.deleted_at is None  # لم نحذفها نحن؛ لا ندّعي ذلك


def test_retention_runs_after_api_backup_and_failure_does_not_fail_backup(
    base, live_db, tmp_path, monkeypatch
):
    from backend.api import views_backup

    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    crypto.store_device_key(base["store"].id, key)
    dest = tmp_path / "local"
    monkeypatch.setattr(views_backup.paths, "backups_dir", lambda: dest)
    monkeypatch.setattr(archive.paths, "db_path", lambda: live_db / "store.db")
    monkeypatch.setattr(archive.paths, "data_dir", lambda: live_db)
    monkeypatch.setattr(archive.paths, "media_dir", lambda: live_db / "media")
    out = views_backup.run_backup(base["users"]["owner"], "local", "manual")
    assert out["status"] == "succeeded" and out["retention"]["considered"] == 1
    monkeypatch.setattr(retention, "apply", lambda *a, **k: 1 / 0)
    out = views_backup.run_backup(base["users"]["owner"], "local", "manual")
    assert out["status"] == "succeeded" and out["retention"] is None
    assert len(list(dest.glob("*.rafbackup"))) == 2


# ---------- بوابة: فصل الفلاشة / امتلاء القرص أثناء النسخ ----------


@pytest.mark.parametrize(
    "err, expect",
    [
        (OSError(errno.ENXIO, "Device not configured"), "فُصلت الفلاشة"),
        (OSError(errno.ENODEV, "No such device"), "فُصلت الفلاشة"),
        (OSError(errno.ENOSPC, "No space left on device"), "لا مساحة كافية"),
        (OSError(errno.EIO, "Input/output error"), "خطأ قراءة/كتابة"),
    ],
)
def test_gate_media_failure_mid_write_fails_clearly_and_keeps_previous(
    base, live_db, tmp_path, monkeypatch, err, expect
):
    dest = tmp_path / "usb"
    first = _make(base, live_db, dest)

    def partial_write(target, manifest, payload):
        Path(target).write_bytes(payload[: len(payload) // 2])  # كتابة جزئية ثم انقطاع
        raise err

    monkeypatch.setattr(archive, "_write_archive", partial_write)
    with pytest.raises(BackupError) as info:
        _make(base, live_db, dest)
    assert expect in str(info.value) and err.strerror in str(info.value)
    job = BackupJob.objects.get(status=JobStatus.FAILED)
    assert expect in job.error and job.finished_at is not None
    assert BackupArtifact.objects.count() == 1
    assert sorted(p.name for p in dest.iterdir()) == [Path(first.path).name]  # لا ملف جزئي
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    ex = restore.extract(Path(first.path), key, tmp_path / "s")  # السابقة سليمة بالكامل
    assert _rows(ex.db_path) == [("a", 4500), ("b", 1500)]


def test_gate_volume_vanishes_entirely_during_write(base, live_db, tmp_path, monkeypatch):
    dest = tmp_path / "usb"
    first = _make(base, live_db, dest)
    backup_of_first = tmp_path / "copy.rafbackup"
    shutil.copyfile(first.path, backup_of_first)

    def vanish(target, manifest, payload):
        shutil.rmtree(dest)  # الفلاشة اختفت بمجلدها
        raise OSError(errno.ENOENT, "No such file or directory")

    monkeypatch.setattr(archive, "_write_archive", vanish)
    with pytest.raises(BackupError, match="فُصلت الفلاشة"):
        _make(base, live_db, dest)
    assert BackupJob.objects.filter(status=JobStatus.FAILED).count() == 1
    restore.inspect(backup_of_first)  # ما كُتب قبل الفصل سليم حيثما كان


# ---------- فحوص الاستعادة الكاملة على القاعدة الحية ----------


@pytest.fixture
def live_store(base, live_db, tmp_path, monkeypatch):
    """مجلد بيانات حي مستقل: نسخة من live_db مع صف إضافي بعد أخذ النسخة الاحتياطية."""
    data = tmp_path / "live-data"
    monkeypatch.setenv("RAF_DATA_DIR", str(data))
    data.mkdir()
    art = _make(base, live_db, tmp_path / "usb")
    shutil.copyfile(live_db / "store.db", data / "store.db")
    (data / "settings.json").write_text('{"printer_id": "live"}', encoding="utf-8")
    (data / "media").mkdir()
    (data / "media" / "live.png").write_bytes(b"LIVE")
    conn = sqlite3.connect(data / "store.db")
    conn.execute("INSERT INTO sales_sale VALUES ('c', 999)")
    conn.commit()
    conn.close()
    key = crypto.derive_key(PHRASE, bytes(base["store"].kdf_salt))
    assert paths.db_path() == data / "store.db"
    return {"data": data, "archive": Path(art.path), "key": key, "store": base["store"]}


def _live_rows(data):
    return _rows(data / "store.db")


def _assert_untouched(data):
    assert _live_rows(data) == [("a", 4500), ("b", 1500), ("c", 999)]
    assert (data / "settings.json").read_text(encoding="utf-8") == '{"printer_id": "live"}'
    assert (data / "media" / "live.png").read_bytes() == b"LIVE"
    assert not (data / ".restore-staging").exists()
    assert not list(data.glob(".restore-previous-*"))
    assert runtime.accepting_writes()
    assert RestoreEvent.objects.count() == 0


def test_restore_live_roundtrip_with_safety_copy_and_event(live_store):
    data = live_store["data"]
    event = restore.restore_live(live_store["archive"], live_store["key"], performed_by=None)
    assert _live_rows(data) == [("a", 4500), ("b", 1500)]
    assert (data / "media" / "sounds" / "beep.wav").read_bytes() == b"RIFF-beep"
    assert not (data / "media" / "live.png").exists()
    assert (data / "settings.json").read_text(encoding="utf-8").strip() == '{"lang": "ar"}'
    safety = Path(event.safety_copy_path)
    assert safety.exists() and _rows(safety) == [("a", 4500), ("b", 1500), ("c", 999)]
    assert event.result == "restored" and "requires_restart" in event.detail
    assert event.previous_run_id == runtime.RUN_ID
    assert not (data / ".restore-staging").exists() and not list(data.glob(".restore-previous-*"))
    assert not runtime.accepting_writes()  # تبقى موقوفة حتى إعادة التشغيل


def _forge(store, tmp_path, members, last_sequence=1):
    key = crypto.derive_key(PHRASE, bytes(store.kdf_salt))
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
            files.append(
                {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            )
    compressed = zstandard.ZstdCompressor().compress(buf.getvalue())
    m = Manifest(
        store_id=str(store.id),
        store_name="x",
        backup_id=str(uuid.uuid4()),
        created_at="2026-11-02T00:00:00+00:00",
        app_version="0.1.0",
        schema_version=1,
        last_sequence=last_sequence,
        run_id="r",
        kdf={**crypto.KDF_PARAMS, "salt": bytes(store.kdf_salt).hex()},
        cipher="aes-256-gcm",
        nonce="",
        payload_sha256="",
        payload_size=0,
        compression="zstd",
        files=files,
    )
    nonce, ct = crypto.encrypt(key, compressed, m.aad())
    m.nonce, m.payload_sha256, m.payload_size = nonce.hex(), hashlib.sha256(ct).hexdigest(), len(ct)
    path = tmp_path / f"forged-{uuid.uuid4().hex[:6]}.rafbackup"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", m.to_json())
        zf.writestr("payload.bin", ct)
    return path, key


def _sqlite_bytes(tmp_path, seq):
    p = tmp_path / f"db-{seq}.sqlite"
    conn = sqlite3.connect(p)
    conn.executescript(
        "CREATE TABLE core_sequence (scope TEXT PRIMARY KEY, last INTEGER);"
        f"INSERT INTO core_sequence VALUES ('global', {seq});"
    )
    conn.commit()
    conn.close()
    return p.read_bytes()


def test_gate_zip_slip_archive_rejected_without_touching_live_db(live_store, tmp_path):
    data = live_store["data"]
    evil = tmp_path / "evil.txt"
    path, key = _forge(
        live_store["store"],
        tmp_path,
        [("store.db", _sqlite_bytes(tmp_path, 1), "file"), ("../evil.txt", b"pwned", "file")],
    )
    with pytest.raises(CorruptArchiveError):
        restore.restore_live(path, key)
    assert not evil.exists() and not (tmp_path / "live-data" / "evil.txt").exists()
    _assert_untouched(data)


def test_gate_symlink_member_rejected(live_store, tmp_path):
    path, key = _forge(
        live_store["store"],
        tmp_path,
        [("store.db", _sqlite_bytes(tmp_path, 1), "file"), ("media/x", "/etc/passwd", "sym")],
    )
    with pytest.raises(CorruptArchiveError):
        restore.restore_live(path, key)
    _assert_untouched(live_store["data"])


def test_gate_tampered_payload_and_wrong_phrase_rejected(live_store, tmp_path):
    src = live_store["archive"]
    with zipfile.ZipFile(src) as zf:
        manifest, payload = zf.read("manifest.json"), bytearray(zf.read("payload.bin"))
    payload[len(payload) // 3] ^= 0x01
    bad = tmp_path / "bad.rafbackup"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("manifest.json", manifest)
        zf.writestr("payload.bin", bytes(payload))
    with pytest.raises(CorruptArchiveError):
        restore.restore_live(bad, live_store["key"])
    m = restore.inspect(src)
    with pytest.raises(WrongKeyError):
        restore.restore_live(src, restore.key_from_phrase(m, PHRASE.replace("abuse", "zoo")))
    _assert_untouched(live_store["data"])


def test_gate_corrupt_sqlite_and_inconsistent_sequence_rejected(live_store, tmp_path):
    bad_db, key = _forge(
        live_store["store"], tmp_path, [("store.db", b"SQLite format 3\0" + b"x" * 500, "file")]
    )
    with pytest.raises(CorruptArchiveError):
        restore.restore_live(bad_db, key)
    # قاعدة سليمة لكن manifest يدّعي تسلسلاً آخر (manifest غير مشمول كله بالـAAD)
    mismatch, key = _forge(
        live_store["store"],
        tmp_path,
        [("store.db", _sqlite_bytes(tmp_path, 5), "file")],
        last_sequence=99,
    )
    with pytest.raises(CorruptArchiveError, match="تسلسل"):
        restore.restore_live(mismatch, key)
    _assert_untouched(live_store["data"])


def test_insufficient_space_refused_before_extraction(live_store, monkeypatch):
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(restore, "disk_usage", lambda p: Usage(10**12, 10**12, 1024))
    with pytest.raises(BackupError, match="المساحة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_untouched(live_store["data"])
    m = restore.inspect(live_store["archive"])
    assert restore.required_space(m) > m.payload_size + restore.SPACE_MARGIN


def test_failure_mid_switch_rolls_back_db_settings_and_media(live_store, monkeypatch):
    data = live_store["data"]
    real_move = shutil.move
    media_target = str(paths.media_dir())

    def failing_move(src, dst, *a, **k):
        if str(dst) == media_target and ".restore-staging" in str(src):
            raise OSError(errno.EIO, "Input/output error")  # عطب أثناء وضع الوسائط الجديدة
        return real_move(src, dst, *a, **k)

    monkeypatch.setattr(restore.shutil, "move", failing_move)
    with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_untouched(data)
    safeties = list(paths.backups_dir().glob("safety-before-restore-*.db"))
    assert len(safeties) == 1 and _rows(safeties[0]) == [("a", 4500), ("b", 1500), ("c", 999)]


def test_safety_snapshot_failure_aborts_before_any_change(live_store, monkeypatch):
    def boom(src, dest):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(restore, "snapshot_database", boom)
    with pytest.raises(BackupError, match="نسخة أمان"):
        restore.restore_live(live_store["archive"], live_store["key"])
    _assert_untouched(live_store["data"])


def test_stale_wal_is_not_applied_to_restored_db(live_store):
    data = live_store["data"]
    (data / "store.db-wal").write_bytes(b"stale wal")
    (data / "store.db-shm").write_bytes(b"stale shm")
    restore.restore_live(live_store["archive"], live_store["key"])
    assert not (data / "store.db-wal").exists() and not (data / "store.db-shm").exists()
    assert _live_rows(data) == [("a", 4500), ("b", 1500)]
