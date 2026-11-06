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


# ---------- الطلبات الجارية: الاستعادة تنتظرها قبل لقطة الأمان (5-W5، 5-X1) ----------
# لكل خيط رصّة حِقَب الطلبات الجارية (كتابةً وقراءةً على حدة): طلب بدأ في حقبة أسبق من حقبة
# التبديل الحالية هو ما اجتاز البوابة قبل إغلاق النافذة فيُنتظر؛ ما بدأ بعدها يُرفض في البوابة
# ولا يمس القاعدة فلا يُنتظر، وإلا لم يهبط العدّ تحت حمل مستمر وانتهت مهلة الاستعادة (N-030)
_switch_epoch = 0
_writes_by_thread: dict[int, list[int]] = {}
_reads_by_thread: dict[int, list[int]] = {}


def _begin(table: dict[int, list[int]]) -> None:
    with _lock:
        table.setdefault(threading.get_ident(), []).append(_switch_epoch)


def _end(table: dict[int, list[int]]) -> None:
    with _lock:
        tid = threading.get_ident()
        stack = table.get(tid)
        if stack:
            stack.pop()
            if not stack:
                table.pop(tid, None)


def begin_write() -> None:
    _begin(_writes_by_thread)


def end_write() -> None:
    _end(_writes_by_thread)


def writes_in_flight() -> int:
    with _lock:
        return sum(len(s) for s in _writes_by_thread.values())


def writes_in_flight_elsewhere() -> int:
    """طلبات الكتابة في خيوط أخرى: طلب الاستعادة نفسه كتابة جارية فلا ينتظر نفسه."""
    with _lock:
        me = threading.get_ident()
        return sum(len(s) for tid, s in _writes_by_thread.items() if tid != me)


def begin_read() -> None:
    _begin(_reads_by_thread)


def end_read() -> None:
    _end(_reads_by_thread)


def reads_in_flight_elsewhere() -> int:
    with _lock:
        me = threading.get_ident()
        return sum(len(s) for tid, s in _reads_by_thread.items() if tid != me)


def stale_requests_elsewhere() -> int:
    """طلبات خيوط أخرى بدأت قبل الحقبة الحالية للتبديل (كتابةً أو قراءةً): هي وحدها ما تنتظره
    الاستعادة بعد إغلاق النافذة."""
    with _lock:
        me = threading.get_ident()
        return sum(
            sum(1 for epoch in stack if epoch < _switch_epoch)
            for table in (_writes_by_thread, _reads_by_thread)
            for tid, stack in table.items()
            if tid != me
        )


# ---------- تبديل القاعدة (الاستعادة): لا اتصال بالقاعدة من أي طلب أثناء النافذة ----------

_switching = False


def begin_switch() -> None:
    """بين تنحية القاعدة الحية ووضع الجديدة: أي اتصال ORM ينشئ قاعدة فارغة في مكانها (5-T1).
    يفتح حقبة جديدة: ما يبدأ من طلبات بعدها يُرفض في البوابة ولا يمس القاعدة، فلا تنتظره الاستعادة
    (N-030)؛ ما بدأ قبلها هو ما يُنتظر."""
    global _switching, _switch_epoch
    with _lock:
        _switching = True
        _switch_epoch += 1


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
