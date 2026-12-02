"""إصلاحات بوابة المرحلة 5 (N-012). كُتبت لتفشل قبل الإصلاح (خطة المراجعة، القسم 6).

5-1 إعادة فتح نسخة مستوردة في وضع المدير تظل تحتاج المفتاح؛ 5-2 فشل فتح المجلد لـfsync
(Windows) لا يُفشل نسخة كُتبت فعلاً؛ 5-3 معاملات اشتقاق مفتاح خبيثة تُرفض بوضوح؛ 5-4 الرجوع
بعد فشل الاستعادة يحفظ ما التُزم به في WAL؛ 5-5 الاحتفاظ لا يحذف أحدث نسخة سليمة؛ 5-6 استيراد
أقدم من نسخة مستوردة يُكشف؛ ورقم المخطط يتبع الترحيلات.
"""

import datetime as dt
import errno
import json
import os
import sqlite3
import zipfile
from pathlib import Path

import pytest
from django.utils import timezone

from backend.backup import archive, crypto, reader, restore, retention
from backend.backup.errors import BackupError, CorruptArchiveError, WrongKeyError
from backend.backup.models import BackupArtifact, JobStatus
from backend.core import version
from tests.test_backup import PHRASE, _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import _backdate, live_store  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def _key(base, phrase=PHRASE):
    return crypto.derive_key(phrase, bytes(base["store"].kdf_salt))


# ---------- 5-1: وضع المدير لا يتجاوز العبارة لنسخة سبق استيرادها ----------


def test_reader_reopen_of_imported_backup_still_requires_the_key(
    base, live_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    art = _make(base, live_db, tmp_path / "usb")
    key, wrong = _key(base), _key(base, "zoo " * 12)
    root, imported = reader.import_for_reader(Path(art.path), key)
    assert imported
    with pytest.raises(WrongKeyError):
        reader.import_for_reader(Path(art.path), wrong)
    root2, imported2 = reader.import_for_reader(Path(art.path), key)
    assert root2 == root and not imported2
    # علامة من إصدار سابق بلا بصمة مفتاح: لا تُقبل دون التحقق بالمفتاح
    marker = root / reader.MARKER
    data = json.loads(marker.read_text(encoding="utf-8"))
    data.pop("key_check")
    marker.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(WrongKeyError):
        reader.import_for_reader(Path(art.path), wrong)
    assert _rows(root / "store.db") == [("a", 4500), ("b", 1500)]


# ---------- 5-2: fsync المجلد على Windows ----------


def test_backup_succeeds_when_directory_open_for_fsync_is_denied(
    base, live_db, tmp_path, monkeypatch
):
    dest = tmp_path / "usb"
    real_open = os.open

    def windows_like_open(path, flags, *args, **kwargs):
        # على Windows يفشل فتح مجلد الوجهة للقراءة بعد أن كُتب الملف ونُقل
        if isinstance(path, (str, bytes, os.PathLike)) and os.fsdecode(path) == str(dest):
            raise PermissionError(errno.EACCES, "Permission denied", os.fsdecode(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(archive.os, "open", windows_like_open)
    art = _make(base, live_db, dest)
    assert Path(art.path).is_file() and art.job.status == JobStatus.SUCCEEDED
    assert not list(dest.glob(".*.part"))
    assert BackupArtifact.objects.filter(pk=art.pk).exists()


# ---------- 5-3: manifest بمعاملات خبيثة أو أنواع خاطئة ----------


def _rewrite_manifest(path: Path, mutate) -> None:
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        payload = zf.read("payload.bin")
    mutate(manifest)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("payload.bin", payload)


@pytest.mark.parametrize(
    "patch",
    [
        {"time_cost": "abc"},
        {"memory_kib": 2**40},
        {"parallelism": 0},
        {"time_cost": 10**6},
        {"memory_kib": 4 * 1024**2},
        {"time_cost": True},
        {"name": "scrypt"},
    ],
)
def test_manifest_with_abusive_kdf_params_is_rejected_cleanly(base, live_db, tmp_path, patch):
    art = _make(base, live_db, tmp_path / "usb")
    _rewrite_manifest(Path(art.path), lambda m: m["kdf"].update(patch))
    with pytest.raises(CorruptArchiveError):
        restore.inspect(Path(art.path))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda m: m.update(schema_version="1"),
        lambda m: m.update(last_sequence="x"),
        lambda m: m.update(files="nope"),
        lambda m: m["files"][0].update(size="big"),
        lambda m: m["files"][0].pop("sha256"),
    ],
)
def test_manifest_with_wrong_types_is_rejected_cleanly(base, live_db, tmp_path, mutate):
    art = _make(base, live_db, tmp_path / "usb")
    _rewrite_manifest(Path(art.path), mutate)
    with pytest.raises(CorruptArchiveError):
        restore.inspect(Path(art.path))


# ---------- 5-4: الرجوع يحفظ ما التُزم به في WAL القاعدة السابقة ----------


def test_rollback_keeps_commits_still_in_wal_of_previous_db(live_store, monkeypatch):
    data = live_store["data"]
    held = sqlite3.connect(data / "store.db", isolation_level=None)
    held.execute("PRAGMA journal_mode=WAL")
    held.execute("INSERT INTO sales_sale VALUES ('d', 7)")  # ملتزمة في WAL، لم تُنقل إلى الملف
    assert (data / "store.db-wal").stat().st_size > 0
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        if str(dst) == str(data / "store.db"):
            raise OSError(errno.EIO, "Input/output error")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(restore.os, "replace", failing_replace)
    try:
        with pytest.raises(BackupError, match="أُعيدت الحالة السابقة"):
            restore.restore_live(live_store["archive"], live_store["key"])
        # اتصال جديد قبل إغلاق المحتفَظ به: ما في WAL يجب أن يكون مرئياً
        assert _rows(data / "store.db") == [("a", 4500), ("b", 1500), ("c", 999), ("d", 7)]
    finally:
        held.close()
    assert not list(data.glob(".restore-previous-*")) and not (data / ".restore-staging").exists()


# ---------- 5-5: الاحتفاظ لا يحذف أحدث نسخة سليمة ----------


def test_retention_protects_newest_intact_copy_outside_the_plan(base, live_db, tmp_path):
    dest = tmp_path / "usb"
    # ساعة ثابتة (إذن المالك كتابةً 2026-12-02): قبل الثالثة فجراً كانت «اليوم-أ» (قبل 3 ساعات) تقع في
    # أمس فتحفظها الخطة نفسها لا الحماية؛ الشيفرة سليمة والتوقّعات كما هي
    now = timezone.make_aware(dt.datetime(2026, 11, 4, 12, 0))  # أربعاء ظهراً

    def mk(delta):
        when = now - delta
        return _backdate(_make(base, live_db, dest, now=when), when)

    old = mk(dt.timedelta(days=5))
    yesterday = mk(dt.timedelta(days=1))
    today_a = mk(dt.timedelta(hours=3))
    today_b = mk(dt.timedelta())
    Path(today_b.path).write_bytes(b"garbage" * 100)  # الأحدث تالفة على القرص
    # الخطة (يوميتان): تحفظ اليوم-ب (التالفة) وأمس، وتحذف اليوم-أ ويوم-5.
    # اليوم-أ هي أحدث نسخة سليمة فلا تُحذف؛ يوم-5 تُحذف كالمعتاد.
    out = retention.apply(dest, retention.Policy(2, 0, 0), now=now)
    assert out["deleted"] == 1 and out["skipped"] == ""
    assert out["protected"] == str(today_a.id)
    assert Path(today_a.path).exists() and Path(yesterday.path).exists()
    assert not Path(old.path).exists()
    assert BackupArtifact.objects.get(pk=today_a.pk).deleted_at is None
    assert retention.verify_archive(Path(today_a.path), today_a.sha256)


# ---------- 5-6: استيراد أقدم من نسخة مستوردة ----------


def test_reader_reports_newer_imports_for_an_older_backup(base, live_db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path / "reader-data"))
    key = _key(base)
    older = _make(base, live_db, tmp_path / "usb", now=timezone.now() - dt.timedelta(days=3))
    conn = sqlite3.connect(live_db / "store.db")
    conn.execute("UPDATE core_sequence SET last = 50")
    conn.commit()
    conn.close()
    newer = _make(base, live_db, tmp_path / "usb2", now=timezone.now())
    older_m, newer_m = restore.inspect(Path(older.path)), restore.inspect(Path(newer.path))
    assert reader.newer_imports(older_m) == []  # لا استيراد بعد
    reader.import_for_reader(Path(newer.path), key)
    found = reader.newer_imports(older_m)
    assert [f["backup_id"] for f in found] == [str(newer.backup_id)]
    assert found[0]["last_sequence"] == 50 and found[0]["created_at"] == newer_m.created_at
    assert reader.newer_imports(newer_m) == []  # النسخة ليست أحدث من نفسها
    reader.import_for_reader(Path(older.path), key)
    assert [f["backup_id"] for f in reader.newer_imports(older_m)] == [str(newer.backup_id)]


# ---------- رقم المخطط يتبع الترحيلات ----------


def test_schema_version_follows_migrations(base, live_db, tmp_path):
    from django.apps import apps
    from django.db.migrations.loader import MigrationLoader

    ours = {a.label for a in apps.get_app_configs() if a.name.startswith("backend.")}
    nodes = MigrationLoader(None, ignore_no_migrations=True).graph.nodes
    n = sum(1 for app_label, _name in nodes if app_label in ours)
    assert n > 1
    assert version.SCHEMA_VERSION == n == restore.SCHEMA_VERSION == archive.SCHEMA_VERSION
    art = _make(base, live_db, tmp_path / "usb")
    assert restore.inspect(Path(art.path)).schema_version == n and art.schema_version == n
