"""بوابة المرحلة 6: التحديث يحفظ قاعدة العميل، بنسخة أمان قبل الترحيل ورجوع كامل عند الفشل."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HELPER = Path(__file__).resolve().parent / "_upgrade_helper.py"


def _run(data_dir: Path, mode: str) -> dict:
    env = {**os.environ, "RAF_DATA_DIR": str(data_dir), "RAF_SECRETS_BACKEND": "memory"}
    r = subprocess.run(
        [sys.executable, str(HELPER), mode], env=env, capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_gate_update_keeps_customer_data_with_safety_copy(tmp_path):
    data = tmp_path / "data"
    prep = _run(data, "prepare")
    assert prep["pending"] and not prep["alerts"] and prep["stores"] == ["بقالة قديمة"]
    out = _run(data, "upgrade")
    assert out["result"] == "migrated" and out["alerts"] and out["pending_after"] == []
    assert out["stores"] == ["بقالة قديمة"]
    safety = Path(out["safety_copy"])
    assert safety.exists()
    conn = sqlite3.connect(safety)
    try:
        assert conn.execute("SELECT name FROM core_store").fetchall() == [("بقالة قديمة",)]
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    assert out["history"][0]["result"] == "migrated"
    assert out["history"][0]["app_version"] == "9.9.9"
    again = _run(data, "upgrade")
    assert again["result"] == "up_to_date"


def test_gate_failed_migration_restores_database_exactly(tmp_path):
    data = tmp_path / "data"
    _run(data, "prepare")
    out = _run(data, "fail")
    assert out["raised"] and "أُعيدت" in out["message"]
    assert not out["alerts"]  # ما طُبِّق جزئياً أُزيل بالإرجاع
    assert out["stores"] == ["بقالة قديمة"]
    assert out["pending_after"]  # ما زالت معلّقة؛ التطبيق لم يعمل على قاعدة نصف مرحَّلة
    assert out["history"][0]["result"] == "rolled_back"
    # المحاولة التالية (بعد إصلاح الإصدار) تنجح على نفس البيانات
    fixed = _run(data, "upgrade")
    assert fixed["result"] == "migrated" and fixed["stores"] == ["بقالة قديمة"]


def test_fresh_install_needs_no_safety_copy(tmp_path):
    out = _run(tmp_path / "data", "upgrade")
    assert out["result"] == "fresh_install" and out["history"] == []
    assert not list((tmp_path / "data" / "backups").glob("safety-before-update-*"))
