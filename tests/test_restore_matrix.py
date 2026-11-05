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


# ---------- تقوية المصفوفة (N-022): الأعلام بعد كل استدعاء، حدث الاستعادة، الفشل المزدوج ----------


class MultiInjector(Injector):
    """يحقن فشلاً عند أرقام عدة: الأول في مسار الاستعادة والثاني أثناء الرجوع عنه."""

    def arm(self, fail_at=None, kill_at=None, fail_set=()):
        super().arm(fail_at=fail_at, kill_at=kill_at)
        self.fail_set = set(fail_set)

    def hit(self, name):
        if not self.active:
            return
        self.count += 1
        if self.count == self.kill_at:
            raise Kill(f"kill at {self.count} ({name})")
        if self.count == self.fail_at or self.count in self.fail_set:
            raise OSError(errno.EIO, f"injected failure at {self.count} ({name})")


def _run(inj, archive, key, **arm) -> str:
    from backend.backup.models import RestoreEvent

    RestoreEvent.objects.all().delete()
    inj.arm(**arm)
    try:
        restore.restore_live(archive, key)
        return "ok"
    except Kill:
        return "killed"
    except BackupError:
        return "rolled_back"
    finally:
        inj.active = False


def _assert_in_process(data: Path, old_rows, result: str, case: str) -> str:
    """بعد عودة `restore_live` في العملية نفسها: إما نافذة مغلقة وكتابة مستأنفة وحالة كاملة، أو
    (رجوع ناقص) علامة باقية ونافذة مغلقة وكتابة موقوفة والجانبي باقٍ حتى إعادة التشغيل (5-U1).
    القتل الحقيقي ينهي العملية فلا أعلام تُفحص بعده."""
    from backend.backup.models import RestoreEvent

    if result == "killed":
        return "killed"
    marker = (data / restore.IN_PROGRESS).exists()
    if runtime.switching():
        assert result == "rolled_back", (case, result)
        assert marker and not runtime.accepting_writes(), case
        assert list(data.glob(".restore-previous-*")), case
        assert RestoreEvent.objects.count() == 0, case
        return "halted"
    state = _classify(data, old_rows)
    if result == "ok":  # نجاح: الكتابة تبقى موقوفة حتى إعادة التشغيل المطلوبة
        assert state == "NEW" and not runtime.accepting_writes(), (case, state)
        assert RestoreEvent.objects.count() == 1, case  # الحدث سُجِّل في العملية
    else:
        assert state == "OLD" and runtime.accepting_writes(), (case, state)
        assert not marker, case
        assert RestoreEvent.objects.count() == 0, case
    return result


def _assert_event_matches_final(final: str, case: str) -> None:
    from backend.backup.models import RestoreEvent

    if final == "NEW":
        assert RestoreEvent.objects.count() == 1, (case, "استعادة اكتملت بلا حدث أو بحدثين")
    elif final == "OLD":
        assert RestoreEvent.objects.count() == 0, (case, "حدث استعادة لاستعادة فشلت")


@pytest.mark.parametrize("wal", [False, True], ids=["plain", "wal"])
def test_flags_and_restore_event_after_every_single_failure_or_kill(live_store, monkeypatch, wal):
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    pristine, old_rows = _prepare(data, wal)
    inj = MultiInjector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    seen = set()
    for n in range(1, total + 1):
        for kind in ("fail", "kill"):
            _reset(data, pristine)
            case = f"{kind}@{n}/{total}"
            result = _run(inj, archive, key, **{f"{kind}_at": n})
            seen.add(_assert_in_process(data, old_rows, result, case))
            startup, final = _startup(data, old_rows)
            _assert_invariant(data, old_rows, startup, final, case)
            if not startup.startswith("STOPPED"):
                _assert_event_matches_final(final, case)
    assert {"ok", "rolled_back", "killed"} <= seen, seen


@pytest.mark.parametrize("wal", [False, True], ids=["plain", "wal"])
def test_double_failure_in_restore_then_rollback_leaves_old_or_new_or_waits_for_restart(
    live_store, monkeypatch, wal
):
    """فشل عند n ثم فشل ثانٍ عند m أثناء الرجوع: في العملية إما رجوع كامل أو توقف بعلامة (5-U1)،
    والتشغيل التالي ينتهي إلى الحالة السابقة كاملة أو الجديدة كاملة أو يتوقف والجانبي كامل."""
    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    pristine, old_rows = _prepare(data, wal)
    inj = MultiInjector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    cases, halted = 0, 0
    for n in range(1, total + 1):
        for m in range(n + 1, n + 60):
            _reset(data, pristine)
            case = f"fail@{n}+{m}/{total}"
            result = _run(inj, archive, key, fail_set={n, m})
            if inj.count < m:
                break  # الرجوع عن n أقصر من m: لا عملية ثانية تفشل
            cases += 1
            if _assert_in_process(data, old_rows, result, case) == "halted":
                halted += 1
            startup, final = _startup(data, old_rows)
            _assert_invariant(data, old_rows, startup, final, case)
            if not startup.startswith("STOPPED"):
                _assert_event_matches_final(final, case)
    assert cases >= total and halted > 0, (cases, halted)


@pytest.mark.parametrize("wal", [False, True], ids=["plain", "wal"])
def test_external_open_or_normal_close_after_every_halted_rollback_still_converges(
    live_store, monkeypatch, wal
):
    """بعد كل توقف (رجوع ناقص) يفعل المالك ما تطلبه الرسالة: يغلق التطبيق إغلاقاً عادياً، أو يفتح
    أداةٌ خارجية ما في مكان القاعدة؛ ثم التشغيل التالي ينتهي إلى الحالة السابقة كاملة بالتزاماتها
    أو يتوقف والجانبي كامل (5-V1، N-024/N-025)."""
    import sqlite3
    from contextlib import contextmanager

    from launcher import main as launcher

    # (لا استيراد من tests.test_n025 هنا: يُعيد تنفيذ conftest فيغيّر مجلد البيانات أثناء الاختبار)
    class _Lock:
        def release(self):
            pass

    def _routed_checkpoint(mp, db: Path) -> list:
        calls: list = []

        @contextmanager
        def cursor():
            calls.append(db)
            conn = sqlite3.connect(db, timeout=10)
            conn.execute("PRAGMA journal_mode=WAL")
            try:
                yield conn
            finally:
                conn.close()

        mp.setattr(connections["default"], "cursor", cursor)
        mp.setattr(connections, "close_all", lambda: None)
        return calls

    data, archive, key = live_store["data"], live_store["archive"], live_store["key"]
    pristine, old_rows = _prepare(data, wal)
    inj = MultiInjector()
    _install(monkeypatch, inj)
    total = _count_ops(inj, data, pristine, archive, key)
    halted = 0
    for n in range(1, total + 1):
        for m in range(n + 1, n + 60):
            _reset(data, pristine)
            case = f"fail@{n}+{m}/{total}"
            result = _run(inj, archive, key, fail_set={n, m})
            if inj.count < m:
                break
            if _assert_in_process(data, old_rows, result, case) != "halted":
                continue
            halted += 1
            live = data / "store.db"
            if halted % 2:  # إغلاق عادي للمشغّل (نقطة حفظ WAL إن لم تُتخطَّ)
                with pytest.MonkeyPatch.context() as mp:
                    calls = _routed_checkpoint(mp, live)
                    launcher.shutdown(None, _Lock())
                assert calls == [], case
            elif live.exists():  # أداة خارجية تفتح ما في مكان القاعدة
                conn = sqlite3.connect(live, timeout=10)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.close()
            startup, final = _startup(data, old_rows)
            _assert_invariant(data, old_rows, startup, final, case)
    assert halted > 0
