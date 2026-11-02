"""settings.json في مجلد البيانات: تفضيلات الجهاز (الطابعة، وجهة النسخ، بصمة مفتاح النسخ).

ليست بيانات تجارية. الكتابة ذرية (ملف مؤقت ثم استبدال).
"""

import json
import os
import threading

from backend.platform import paths

_lock = threading.Lock()
DEFAULTS = {
    "printer_id": "",
    "paper_mm": 80,
    "backup_volume_id": "",
    "backup_key_fingerprint": "",
    "backup_retention": {"daily": 7, "weekly": 4, "monthly": 3},
    "language": "ar",  # لغة المتجر الافتراضية (شاشة الدخول)
    "receipt_language": "ar",  # لغة الإيصال: إعداد مستقل (أمر العمل 9)
    "onboarding": {},  # متابعة الإعداد الأول (الخطوات 5–10): {خطوة: done|skipped}
}


def _path():
    return paths.data_dir() / "settings.json"


def load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}


def update(**changes) -> dict:
    unknown = set(changes) - set(DEFAULTS)
    if unknown:
        raise KeyError(f"إعداد غير معروف: {sorted(unknown)}")
    with _lock:
        data = {**load(), **changes}
        tmp = _path().with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, _path())
    return data
