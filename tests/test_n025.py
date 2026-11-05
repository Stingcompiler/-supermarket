"""N-025 (إعادة المراجعة السادسة لبوابة 5، 2026-11-05). كُتبت لتفشل قبل الإصلاح.

5-V1 (شق المشغّل): بعد رجوع ناقص تطلب الرسالة إغلاق التطبيق. نقطة الحفظ عند الإغلاق
(`launcher.main._checkpoint_database`) كانت تفتح اتصالاً بلا فحص الأعلام فتدمج سجل WAL القاعدة
القديمة في نسخة الأمان الموضوعة مكانها، فيعيد التشغيل التالي القديمة بلا صفوفها الملتزمة.
وفحص الحالة يحمل `restart_required` لتعرض الواجهة رسالة «أعد التشغيل»، والصفحة نفسها تُحمَّل
(لا JSON خام) لتعرضها.
"""

import errno
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest
from django.db import connections

from backend.backup import restore
from backend.backup.errors import BackupError
from backend.core import runtime
from launcher import main as launcher
from tests.test_backup import live_db  # noqa: F401 (fixture)
from tests.test_n022 import _restart
from tests.test_n023 import _client
from tests.test_phase5_backup_gate import live_store  # noqa: F401 (fixture)
from tests.test_restore_matrix import _classify, _prepare, _reset

pytestmark = pytest.mark.django_db


INIT_PRAGMAS = ("PRAGMA journal_mode=WAL", "PRAGMA synchronous=FULL")  # كما في init_command


class _Lock:
    def release(self):
        pass


def _route_checkpoint_to(monkeypatch, db: Path) -> list:
    """اتصال Django في التشغيل الحقيقي هو `store.db` في مجلد البيانات؛ في الاختبار يوجَّه إليه."""
    calls: list = []

    @contextmanager
    def cursor():
        calls.append(db)
        conn = sqlite3.connect(db, timeout=10)
        for pragma in INIT_PRAGMAS:  # init_command في الإعدادات
            conn.execute(pragma)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(connections["default"], "cursor", cursor)
    monkeypatch.setattr(connections, "close_all", lambda: None)
    return calls


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


def test_normal_close_after_a_halted_rollback_keeps_the_committed_wal_rows(live_store, monkeypatch):
    data = live_store["data"]
    pristine, old_rows = _prepare(data, wal=True)
    _reset(data, pristine)  # السجل يحمل صفاً ملتزماً لم يُنقل إلى القاعدة
    live = data / "store.db"
    wal = Path(str(live) + "-wal")
    assert wal.stat().st_size > 0
    settings_path = data / "settings.json"
    real_rename, real_replace = os.rename, os.replace

    # التهيئة بإذن المالك (DECISIONS ج، 2026-11-06): بعد D-145 يُنحّى السجل قبل القاعدة فلا يبقى
    # بلا قاعدته؛ التوقف يُفتعل بفشل وضع الإعدادات ثم فشل إعادتها، والسجل القديم في مكانه مع قاعدته
    def fail_placing_settings(src, dst, *a, **kw):
        if Path(dst) == settings_path:
            raise PermissionError(errno.EACCES, "settings.json locked")
        return real_replace(src, dst, *a, **kw)

    def fail_settings_back(src, dst, *a, **kw):
        if Path(dst) == settings_path:
            raise PermissionError(errno.EACCES, "settings.json still locked")
        return real_rename(src, dst, *a, **kw)

    monkeypatch.setattr(restore.os, "replace", fail_placing_settings)
    monkeypatch.setattr(restore.os, "rename", fail_settings_back)
    with pytest.raises(BackupError, match="أعد تشغيل"):
        restore.restore_live(live_store["archive"], live_store["key"])
    monkeypatch.setattr(restore.os, "replace", real_replace)
    monkeypatch.setattr(restore.os, "rename", real_rename)
    assert runtime.restart_required()
    assert wal.stat().st_size > 0  # سجل القديمة بالتزاماته بجوار نسخة الأمان
    # سياق منفصل: `monkeypatch.undo()` كان سيلغي أيضاً مجلد البيانات الذي ضبطه `live_store`
    with pytest.MonkeyPatch.context() as mp:
        calls = _route_checkpoint_to(mp, live)
        launcher.shutdown(None, _Lock())  # المالك يغلق التطبيق كما طُلب
    assert _restart() == "up_to_date"
    assert _classify(data, old_rows) == "OLD"  # الصف الملتزم في السجل عاد مع القاعدة
    assert calls == []  # لا اتصال بالقاعدة أثناء رجوع لم يكتمل


@pytest.mark.parametrize("flag", ["switching", "restart_required"])
def test_close_skips_the_checkpoint_while_the_database_is_being_switched(
    live_store, monkeypatch, flag
):
    calls = _route_checkpoint_to(monkeypatch, live_store["data"] / "store.db")
    if flag == "switching":
        runtime.begin_switch()
    else:
        runtime.require_restart()
    launcher.shutdown(None, _Lock())
    assert calls == []


def test_normal_close_still_checkpoints(live_store, monkeypatch):
    calls = _route_checkpoint_to(monkeypatch, live_store["data"] / "store.db")
    launcher.shutdown(None, _Lock())
    assert len(calls) == 1  # المسار العادي لم يتغير


def test_restart_required_blocks_the_api_but_the_page_still_loads(base):
    c = _client()
    assert c.get("/health/").json()["db_ok"] is True
    runtime.require_restart()
    assert c.get("/health/").json()["db_ok"] is False  # لا اتصال يُفتح
    r = c.get("/api/status/")
    assert r.status_code == 503 and r.json()["error"] == "restart_required"
    # الصفحة ومسارات الواجهة تُخدم (لا تفتح اتصالاً بالقاعدة) لتعرض رسالة «أعد التشغيل»
    for path in ("/", "/pos"):
        assert c.get(path).status_code != 503, path
