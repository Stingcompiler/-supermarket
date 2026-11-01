"""حالة التشغيل الحالي داخل العملية: معرّف التشغيل، سر الإقلاع، علم قبول الكتابة.

يضبطها launcher قبل تشغيل Waitress. لا تُخزَّن على القرص.
"""

import threading
import uuid

RUN_ID = uuid.uuid4().hex

_lock = threading.Lock()
_boot_secret: str | None = None
_accepting_writes = True


def set_boot_secret(secret: str | None) -> None:
    global _boot_secret
    with _lock:
        _boot_secret = secret


def boot_secret() -> str | None:
    return _boot_secret


def stop_accepting_writes() -> None:
    global _accepting_writes
    with _lock:
        _accepting_writes = False


def resume_writes() -> None:
    global _accepting_writes
    with _lock:
        _accepting_writes = True


def accepting_writes() -> bool:
    return _accepting_writes
