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
    """استئناف الكتابة يعني أن العملية سليمة، فيُطفئ معه طلب إعادة التشغيل (لا يُستدعى بعد رجوع
    ناقص إلا في تشغيل جديد)."""
    global _accepting_writes, _restart_required
    with _lock:
        _accepting_writes = True
        _restart_required = False


def accepting_writes() -> bool:
    return _accepting_writes


# ---------- طلبات الكتابة الجارية: الاستعادة تنتظرها قبل لقطة الأمان (5-W5) ----------
_writes_by_thread: dict[int, int] = {}


def begin_write() -> None:
    with _lock:
        tid = threading.get_ident()
        _writes_by_thread[tid] = _writes_by_thread.get(tid, 0) + 1


def end_write() -> None:
    with _lock:
        tid = threading.get_ident()
        left = _writes_by_thread.get(tid, 0) - 1
        if left > 0:
            _writes_by_thread[tid] = left
        else:
            _writes_by_thread.pop(tid, None)


def writes_in_flight() -> int:
    with _lock:
        return sum(_writes_by_thread.values())


def writes_in_flight_elsewhere() -> int:
    """طلبات الكتابة في خيوط أخرى: طلب الاستعادة نفسه كتابة جارية فلا ينتظر نفسه."""
    with _lock:
        me = threading.get_ident()
        return sum(n for tid, n in _writes_by_thread.items() if tid != me)


# طلبات القراءة الجارية: قد تفتح اتصالاً بالقاعدة أثناء نافذة التبديل فتمسك فهرس سجلها أو تحذفه
# حين تُغلق (5-X1)؛ الاستعادة تغلق النافذة أولاً ثم تنتظر انتهاء ما اجتاز البوابة قبلها
_reads_by_thread: dict[int, int] = {}


def begin_read() -> None:
    with _lock:
        tid = threading.get_ident()
        _reads_by_thread[tid] = _reads_by_thread.get(tid, 0) + 1


def end_read() -> None:
    with _lock:
        tid = threading.get_ident()
        left = _reads_by_thread.get(tid, 0) - 1
        if left > 0:
            _reads_by_thread[tid] = left
        else:
            _reads_by_thread.pop(tid, None)


def reads_in_flight_elsewhere() -> int:
    with _lock:
        me = threading.get_ident()
        return sum(n for tid, n in _reads_by_thread.items() if tid != me)


# ---------- تبديل القاعدة (الاستعادة): لا اتصال بالقاعدة من أي طلب أثناء النافذة ----------

_switching = False


def begin_switch() -> None:
    """بين تنحية القاعدة الحية ووضع الجديدة: أي اتصال ORM ينشئ قاعدة فارغة في مكانها (5-T1)."""
    global _switching
    with _lock:
        _switching = True


def end_switch() -> None:
    global _switching
    with _lock:
        _switching = False


def switching() -> bool:
    return _switching


# ---------- رجوع ناقص بعد استعادة فاشلة: لا شيء يعمل حتى إعادة التشغيل (5-U1) ----------
_restart_required = False


def require_restart() -> None:
    """جزء من الحالة السابقة ما زال في المجلد الجانبي: النافذة تبقى مغلقة والكتابة موقوفة، وكل طلب
    يقول «أعد التشغيل» حتى يستكمل التشغيل التالي الرجوع من العلامة."""
    global _restart_required
    with _lock:
        _restart_required = True


def restart_required() -> bool:
    return _restart_required


# ---------- الوضع: متجر أو قراءة نسخة (وضع المدير) ----------

STORE = "store"
READER = "reader"
_mode = STORE
_reader_info: dict | None = None


def mode() -> str:
    return _mode


def reader_info() -> dict | None:
    return _reader_info


def set_mode(new_mode: str, info: dict | None = None) -> None:
    global _mode, _reader_info
    if new_mode not in (STORE, READER):
        raise ValueError(new_mode)
    with _lock:
        _mode = new_mode
        _reader_info = info if new_mode == READER else None
