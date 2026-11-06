"""N-030 (تحقق ما بعد D-148، 2026-11-06). كُتب ليفشل قبل الإصلاح.

الوسيط يعدّ كل طلب قبل الفحص (D-148)، فالطلبات التي تصل بعد إغلاق النافذة وتُرفض تُعدّ لحظات؛ تحت
حمل مستمر لا يهبط العدّ إلى صفر فتنتهي مهلة الاستعادة وتُرفض. الانتظار يجب أن يقتصر على ما بدأ قبل
إغلاق النافذة (حقبة التبديل): ما بعدها يُرفض في البوابة ولا يمس القاعدة فلا يُنتظر.
"""

import threading
import time

import pytest
from django.http import JsonResponse
from django.test import RequestFactory

from backend.backup import restore
from backend.core import runtime
from backend.core.middleware import WriteGateMiddleware

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


def test_the_wait_ends_under_continuous_load_and_nothing_enters_the_view_after_it(
    monkeypatch, base
):
    monkeypatch.setattr(restore, "INFLIGHT_WAIT_S", 1.0)
    state = {"waited": False, "entered_after_wait": 0, "entered": 0}

    def view(request):
        state["entered"] += 1
        if state["waited"]:
            state["entered_after_wait"] += 1
        return JsonResponse({})

    gate = WriteGateMiddleware(view)
    rf = RequestFactory()
    stop = threading.Event()

    def hammer():
        req = rf.post("/api/x/", data="{}", content_type="application/json")
        while not stop.is_set():
            gate(req)

    threads = [threading.Thread(target=hammer) for _ in range(3)]
    for t in threads:
        t.start()
    try:
        time.sleep(0.05)
        assert state["entered"] > 0
        runtime.stop_accepting_writes()
        runtime.begin_switch()  # ترتيب restore_live: النافذة تُغلق ثم يُنتظر ما اجتازها قبلاً
        started = time.monotonic()
        assert restore._wait_for_inflight_requests()  # كان ينتهي بمهلته تحت الحمل
        assert time.monotonic() - started < 0.9
        state["waited"] = True
        time.sleep(0.05)
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert state["entered_after_wait"] == 0  # ما بعد الإغلاق يُرفض في البوابة ولا يمس القاعدة


def test_requests_that_began_before_the_window_closed_are_still_waited_for():
    release = threading.Event()
    seen = {}

    def old_request():
        runtime.begin_read()  # بدأ قبل إغلاق النافذة
        try:
            release.wait(5)
        finally:
            runtime.end_read()

    t = threading.Thread(target=old_request)
    t.start()
    time.sleep(0.02)
    runtime.begin_switch()
    seen["stale_before_release"] = runtime.stale_requests_elsewhere()
    runtime.begin_write()  # طلب جديد بعد الإغلاق في خيط آخر لا يُنتظر
    runtime.end_write()
    timer = threading.Timer(0.2, release.set)
    timer.start()
    started = time.monotonic()
    assert restore._wait_for_inflight_requests()
    waited = time.monotonic() - started
    t.join()
    assert seen["stale_before_release"] == 1 and 0.15 <= waited < 2.0


def test_a_request_from_a_later_epoch_in_another_thread_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(restore, "INFLIGHT_WAIT_S", 0.5)
    runtime.begin_switch()
    release = threading.Event()

    def new_request():  # يصل بعد إغلاق النافذة: سيُرفض في البوابة
        runtime.begin_write()
        try:
            release.wait(5)
        finally:
            runtime.end_write()

    t = threading.Thread(target=new_request)
    t.start()
    time.sleep(0.02)
    try:
        assert runtime.writes_in_flight_elsewhere() == 1
        assert runtime.stale_requests_elsewhere() == 0
        assert restore._wait_for_inflight_requests()
    finally:
        release.set()
        t.join()
