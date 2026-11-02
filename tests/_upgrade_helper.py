"""تحديث على قاعدة ملف حقيقية (يُشغَّل في عملية فرعية بمجلد بيانات مستقل).

prepare : قاعدة مرحَّلة بالكامل ثم إرجاع تطبيق alerts إلى الصفر (= إصدار قديم) مع بيانات متجر
upgrade : migrate_with_safety الحقيقي
fail    : ترحيل يطبَّق جزئياً ثم يفشل؛ يجب أن تعود القاعدة كما كانت
report  : الحالة الحالية
"""

import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402

from backend.core import upgrade  # noqa: E402
from backend.platform import paths  # noqa: E402


def tables():
    conn = sqlite3.connect(f"file:{paths.db_path()}?mode=ro", uri=True)
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        stores = conn.execute("SELECT name FROM core_store").fetchall()
        return {"alerts": "alerts_rule" in names, "stores": [s[0] for s in stores]}
    finally:
        conn.close()


mode = sys.argv[1]
out: dict = {}
if mode == "prepare":
    call_command("migrate", interactive=False, verbosity=0)
    from backend.core.models import Store

    Store.objects.create(name="بقالة قديمة", kdf_salt=os.urandom(16), setup_completed=True)
    call_command("migrate", "alerts", "zero", interactive=False, verbosity=0)
    out = {"pending": upgrade.pending_migrations()}
elif mode == "upgrade":
    out = upgrade.migrate_with_safety(app_version="9.9.9")
elif mode == "fail":

    def broken():
        call_command("migrate", interactive=False, verbosity=0)  # يطبَّق فعلاً
        raise RuntimeError("simulated failure after partial migration")

    try:
        upgrade.migrate_with_safety(broken, app_version="9.9.9")
        out = {"raised": False}
    except upgrade.UpgradeError as exc:
        out = {"raised": True, "message": str(exc)}
out.update(tables())
out["history"] = upgrade.history()
out["pending_after"] = upgrade.pending_migrations()
print(json.dumps(out, ensure_ascii=False, default=str))
