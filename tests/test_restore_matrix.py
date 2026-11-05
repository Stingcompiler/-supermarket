"""مصفوفة الاستعادة: فشل محقون أو قتل محاكى عند كل عملية ملفات، ثم تشغيل تالٍ (خطة المراجعة 3.2).

الخاصية: بعد أي فشل أو انقطاع تيار في أي خطوة من `restore_live` أو من الاسترداد عند التشغيل، ينتهي
التشغيل التالي إلى الحالة السابقة كاملة (قاعدة وإعدادات ووسائط وما التُزم به في WAL) أو إلى
الحالة الجديدة كاملة؛ لا خلط ولا قاعدة فارغة ولا متجر «تثبيت جديد»، والكتابة مستأنفة ولا علامة
باقية. حالة واحدة فقط مقبولة غير ذلك: توقف التشغيل برسالة مع بقاء العلامة والحالة السابقة كاملة
في المجلد الجانبي (قفل لم يزل).

كُتبت بعد إعادة المراجعة الرابعة لبوابة 5 (N-020): الحالات المنفردة لم تلتقط ما التقطته المصفوفة.
"""

import errno
import os
import pathlib
import shutil
import sqlite3
from pathlib import Path

import pytest
from django.db import connections

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.core import runtime, upgrade
from tests.test_backup import _make, _rows, live_db  # noqa: F401 (fixture)
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

OLD_ROWS = [("a", 4500), ("b", 1500), ("c", 999)]
NEW_ROWS = [("a", 4500), ("b", 1500)]
OLD_SETTINGS, NEW_SETTINGS = '{"printer_id": "live"}', '{"lang": "ar"}'
OLD_MEDIA, NEW_MEDIA = ["live.png"], ["logo.png", "sounds/beep.wav"]


class Kill(BaseException):
    """انقطاع التيار: لا يلتقطه `except Exception`."""


class Injector:
    """يعدّ عمليات الملفات ويحقن فشلاً (OSError) عند رقم أو قتلاً (Kill) عند رقم آخر."""

    def __init__(self):
        self.active = False
        self.count = 0
        self.fail_at = None
        self.kill_at = None

    def arm(self, fail_at=None, kill_at=None):
        self.count, self.fail_at, self.kill_at, self.active = 0, fail_at, kill_at, True

    def hit(self, name):
        if not self.active:
            return
        self.count += 1
        if self.count == self.kill_at:
            raise Kill(f"kill at {self.count} ({name})")
        if self.count == self.fail_at:
            raise OSError(errno.EIO, f"injected failure at {self.count} ({name})")


def _install(monkeypatch, inj: Injector) -> None:
    for mod, attr in (
        (os, "replace"),
        (os, "rename"),
        (os, "unlink"),
        (os, "rmdir"),
        (os, "mkdir"),
        (shutil, "copyfile"),
    ):
        real = getattr(mod, attr)

        def wrapped(*a, _real=real, _name=attr, **kw):
            inj.hit(_name)
            return _real(*a, **kw)

        monkeypatch.setattr(mod, attr, wrapped)
    real_write = pathlib.Path.write_text

    def write_text(self, *a, **kw):
        inj.hit("write_text")
        return real_write(self, *a, **kw)

    monkeypatch.setattr(pathlib.Path, "write_text", write_text)


def _media(data: Path):
    m = data / "media"
    if not m.exists():
        return None
    return sorted(p.relative_to(m).as_posix() for p in m.rglob("*") if p.is_file())


def _classify(data: Path, old_rows) -> str:
    db = data / "store.db"
    rows = _rows(db) if db.exists() else None
    s = data / "settings.json"
    settings = s.read_text(encoding="utf-8").strip() if s.exists() else None
    media = _media(data)
    if (rows, settings, media) == (old_rows, OLD_SETTINGS, OLD_MEDIA):
        return "OLD"
    if (rows, settings, media) == (NEW_ROWS, NEW_SETTINGS, NEW_MEDIA):
        return "NEW"
    return f"MIXED(rows={rows}, settings={settings}, media={media})"


def _prepare(data: Path, wal: bool) -> tuple[Path, list]:
    """نسخة أصلية من مجلد البيانات؛ مع WAL: صف ملتزم غير منقول في السجل فقط."""
    old_rows = list(OLD_ROWS)
    if wal:
        conn = sqlite3.connect(data / "store.db", isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("INSERT INTO sales_sale VALUES ('d', 7)")
        pristine = data.parent / "pristine"
        shutil.copytree(data, pristine)  # الاتصال مفتوح: السجل لم يُنقل بعد
        conn.close()
        old_rows.append(("d", 7))
        chk = data.parent / "chk.db"
        shutil.copyfile(pristine / "store.db", chk)
        assert ("d", 7) not in _rows(chk)  # الصف في WAL وحده
    else:
        pristine = data.parent / "pristine"
        shutil.copytree(data, pristine)
    return pristine, old_rows


def _reset(data: Path, pristine: Path) -> None:
    runtime.end_switch()
    runtime.resume_writes()
    connections.close_all()
    shutil.rmtree(data)
    shutil.copytree(pristine, data)
    for p in (data / "backups").glob("safety-*") if (data / "backups").exists() else []:
        p.unlink()


def _startup(data: Path, old_rows) -> tuple[str, str]:
    """التشغيل التالي: الاسترداد ثم الترحيل الآمن. يعيد (ما قاله التشغيل، تصنيف الحالة)."""
    runtime.end_switch()
    runtime.resume_writes()
    connections.close_all()
    try:
        out = upgrade.migrate_with_safety(lambda: None, "9.9.9")["result"]
    except upgrade.UpgradeError as exc:
        out = "STOPPED: " + str(exc)
    return out, _classify(data, old_rows)


def _assert_invariant(data: Path, old_rows, startup: str, final: str, case: str) -> None:
    marker = (data / restore.IN_PROGRESS).exists()
    if startup.startswith("STOPPED"):
        # مقبول فقط إن بقيت الحالة السابقة كاملة في الجانبي ولم تُنشأ قاعدة فارغة
        asides = list(data.glob(".restore-previous-*"))
        assert marker and asides, (case, startup, final)
        assert not (data / "store.db").exists() or _rows(data / "store.db") in (
            old_rows,
            NEW_ROWS,
        ), (case, startup, final)
        return
    assert startup != "fresh_install", (case, startup, final)
    assert final in ("OLD", "NEW"), (case, startup, final)
    assert not marker, (case, startup)
    assert runtime.accepting_writes(), case
    assert not (data / ".restore-staging").exists(), case
    if final == "NEW":
        assert not list(data.glob(".restore-previous-*")), (case, "الجانبي يُحذف بعد النجاح")


def _count_ops(inj: Injector, data: Path, pristine: Path, archive, key) -> int:
    _reset(data, pristine)
    inj.arm()
    restore.restore_live(archive, key)
    inj.active = False
    return inj.count


@pytest.mark.parametrize("wal", [False, True], ids=["plain", "wal"])
def test_every_single_failure_or_kill_in_restore_leaves_old_or_new_state(
    live_store, monkeypatch, wal
):
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    pristine, old_rows = _prepare(data, wal)
    inj = Injector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    assert total >= 20, total  # عدد العمليات في المسار السليم
    outcomes = {"fail": {}, "kill": {}}
    for n in range(1, total + 1):
        for kind in ("fail", "kill"):
            _reset(data, pristine)
            inj.arm(fail_at=n if kind == "fail" else None, kill_at=n if kind == "kill" else None)
            try:
                restore.restore_live(archive, key)
                in_proc = "ok"
            except Kill:
                in_proc = "killed"
            except BackupError:
                in_proc = "rolled_back"
            finally:
                inj.active = False
            if kind == "fail":
                # الفشل الواحد يُرجَع عنه داخل العملية: الحالة السابقة كاملة والكتابة مستأنفة
                assert in_proc in ("ok", "rolled_back"), (n, in_proc)
                if in_proc == "rolled_back":
                    assert _classify(data, old_rows) == "OLD", (n, _classify(data, old_rows))
                    assert runtime.accepting_writes(), n
            startup, final = _startup(data, old_rows)
            _assert_invariant(data, old_rows, startup, final, f"{kind}@{n}/{total}")
            outcomes[kind][n] = (in_proc, startup, final)
    assert {o[2] for o in outcomes["kill"].values()} <= {"OLD", "NEW"}
    assert "NEW" in {o[2] for o in outcomes["kill"].values()}  # القتل بعد «تم» يبقي الجديدة


@pytest.mark.parametrize("wal", [False, True], ids=["plain", "wal"])
def test_kill_during_recovery_after_a_killed_restore_still_converges(live_store, monkeypatch, wal):
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    pristine, old_rows = _prepare(data, wal)
    inj = Injector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    cases = 0
    for k in range(1, total + 1):  # قتل الاستعادة عند k
        j = 1
        while True:  # ثم قتل الاسترداد عند j، ثم تشغيل ثالث يكتمل
            _reset(data, pristine)
            inj.arm(kill_at=k)
            try:
                restore.restore_live(archive, key)
            except Kill:
                pass
            finally:
                inj.active = False
            if not (data / restore.IN_PROGRESS).exists():
                break  # لا استرداد بعد هذا القتل: المصفوفة الأولى تغطيه
            runtime.end_switch()
            runtime.resume_writes()
            connections.close_all()
            inj.arm(kill_at=j)
            killed = False
            try:
                restore.recover_interrupted()
            except Kill:
                killed = True
            except BackupError:
                pass
            finally:
                inj.active = False
            startup, final = _startup(data, old_rows)
            _assert_invariant(data, old_rows, startup, final, f"restore@{k} recovery@{j}")
            cases += 1
            if not killed:
                break  # الاسترداد اكتمل قبل j: لا نقاط قتل أخرى
            j += 1
    assert cases >= total
