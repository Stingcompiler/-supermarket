"""تبديل قاعدة البيانات الحالية بين قاعدة التشغيل ونسخة قراءة (وضع المدير).

`CONN_MAX_AGE=0` يغلق الاتصال بعد كل طلب، والاتصالات تُنشأ من نفس قاموس الإعدادات،
فتعديله في مكانه يجعل كل طلب لاحق يفتح القاعدة الجديدة. نسخة القراءة تُفتح `mode=ro`
و`query_only` فأي كتابة عرضية تفشل في SQLite نفسها، فوق رفض الوسيط لها (403).
الخروج يعيد الإعدادات السابقة كما كانت حرفياً.
"""

import copy
import threading
from pathlib import Path

from django.db import connections

from . import runtime

_lock = threading.Lock()
_saved: dict | None = None


def enter_reader(db_path: Path, info: dict) -> None:
    global _saved
    with _lock:
        conf = connections.settings["default"]
        if _saved is None:
            _saved = {"NAME": conf["NAME"], "OPTIONS": copy.deepcopy(conf.get("OPTIONS", {}))}
        conf["NAME"] = f"file:{Path(db_path).as_posix()}?mode=ro"
        conf["OPTIONS"] = {"uri": True, "timeout": 10, "init_command": "PRAGMA query_only=ON;"}
        connections.close_all()
        runtime.set_mode(runtime.READER, info)


def exit_reader() -> None:
    global _saved
    with _lock:
        if _saved is not None:
            conf = connections.settings["default"]
            conf["NAME"] = _saved["NAME"]
            conf["OPTIONS"] = _saved["OPTIONS"]
            _saved = None
            connections.close_all()
        runtime.set_mode(runtime.STORE)
