"""الفحص الدوري أثناء تشغيل التطبيق فقط (لا خدمة خلفية): فحص تعويضي فوري عند البدء ثم كل فترة.

لا يكتب في وضع المدير، ولا أثناء إيقاف الكتابة (استعادة/إغلاق)، ولا قبل الإعداد الأول.
"""

from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)

INTERVAL_S = 300


def should_run() -> bool:
    from backend.core import runtime
    from backend.core.models import Store

    if runtime.mode() != runtime.STORE or not runtime.accepting_writes():
        return False
    store = Store.objects.first()
    return bool(store and store.setup_completed)


def tick() -> dict | None:
    """دورة واحدة آمنة: لا ترفع استثناءً أبداً."""
    from django.db import close_old_connections

    from backend.core import runtime

    from . import engine

    close_old_connections()
    runtime.begin_write()  # دورة جارية = كتابة جارية: الاستعادة تنتظرها قبل لقطة الأمان (5-W5)
    try:
        if not should_run():
            return None
        return engine.run_cycle()
    except Exception:  # noqa: BLE001
        log.exception("alert cycle failed")
        return None
    finally:
        # الاتصال يُغلق قبل انتهاء العدّ (5-Y2): وإلا ظنّت الاستعادة الدورة منتهية واتصالها مفتوح
        close_old_connections()
        runtime.end_write()


class Scheduler:
    def __init__(self, interval: float = INTERVAL_S):
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="alerts", daemon=True)

    def start(self) -> Scheduler:
        self._thread.start()
        return self

    def _run(self) -> None:
        tick()  # الفحص التعويضي عند البدء
        while not self._stop.wait(self.interval):
            tick()

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout)


_global: Scheduler | None = None


def start_global() -> None:
    """يبدأه launcher بعد جاهزية الخادم. RAF_ALERT_INTERVAL_S يغيّر الفترة (للاختبار)."""
    import os

    global _global
    if _global is None:
        _global = Scheduler(float(os.environ.get("RAF_ALERT_INTERVAL_S", INTERVAL_S))).start()


def stop_global() -> None:
    global _global
    if _global is not None:
        _global.stop()
        _global = None
