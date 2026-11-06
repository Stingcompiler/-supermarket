"""N-032 (إعادة المراجعة التاسعة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-Y4 `null` أو حروف لا تُرى لا تصير النص «None» أو تجتاز الإلزام في ملاحظة التسوية وسبب عكسها
وسبب عكس التسعير؛
5-Y2 (شق الوسيط) اتصال الطلب بالقاعدة يُغلق قبل انتهاء عدّه (وإلا ظنّته الاستعادة منتهياً وهو
ما زال مفتوحاً)، و`/health` يُعدّ كغيره، ودورة التنبيهات تُغلق اتصالها قبل إنهاء عدّها.
"""

import threading
import uuid

import pytest
from django.db import connection, connections
from django.http import JsonResponse
from django.test import RequestFactory

from backend.alerts import scheduler
from backend.catalog.models import PriceHistory, PriceSource
from backend.core import runtime
from backend.core.middleware import WriteGateMiddleware
from backend.inventory.models import Adjustment
from backend.services import posting as P
from tests.test_n023 import _client, _send

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


# ---------- 3-Y4 ----------


@pytest.mark.parametrize("note", [None, "​", "​‌ ﻿"])
def test_adjustment_with_reason_other_needs_a_visible_note(base, note):
    r = _send(
        _client(),
        "post",
        "/api/inventory/adjustments/",
        {"reason": "other", "qty_milli": -1_000, "product_id": str(base["sugar"].id), "note": note},
    )
    assert r.status_code == 422, (repr(note), r.content)
    assert not Adjustment.objects.exists()


def test_adjustment_note_is_stored_without_invisible_padding_and_never_as_none(base):
    c = _client()
    r = _send(
        c,
        "post",
        "/api/inventory/adjustments/",
        {
            "reason": "damaged",
            "qty_milli": -1_000,
            "product_id": str(base["sugar"].id),
            "note": None,
        },
    )
    assert r.status_code == 201, r.content
    assert Adjustment.objects.get().note == ""
    r = _send(
        c,
        "post",
        "/api/inventory/adjustments/",
        {
            "reason": "other",
            "qty_milli": -1_000,
            "product_id": str(base["sugar"].id),
            "note": "​ كسر ​",
        },
    )
    assert r.status_code == 201, r.content
    assert Adjustment.objects.get(pk=r.json()["id"]).note == "كسر"


@pytest.mark.parametrize("reason", [None, "​", ["x"]])
def test_reversing_an_adjustment_needs_a_visible_reason(base, reason):
    owner = base["users"]["owner"]
    P.post_opening_stock(owner, base["sugar"].id, 5_000, 1_000_000, "op")
    a = Adjustment.objects.create(
        product=base["sugar"], qty_milli=-1_000, reason="damaged", created_by=owner
    )
    P.post_adjustment(owner, a.id, "adj")
    r = _send(_client(), "post", f"/api/inventory/adjustments/{a.id}/reverse/", {"reason": reason})
    assert 400 <= r.status_code < 500, (repr(reason), r.status_code, r.content)
    a.refresh_from_db()
    assert a.status == "posted"


def test_reprice_reversal_reason_null_is_stored_empty_not_none(base):
    c = _client()
    body = {"product_ids": [str(base["sugar"].id)], "mode": "amount", "value": 100, "rounding": 0}
    job = c.post("/api/reprice/jobs/", body, content_type="application/json")
    assert job.status_code == 201, job.content
    rev = c.post(
        f"/api/reprice/jobs/{job.json()['id']}/reverse/",
        {"reason": None},
        content_type="application/json",
    )
    assert rev.status_code == 200, rev.content
    reasons = set(
        PriceHistory.objects.filter(source=PriceSource.BULK_REVERSAL).values_list(
            "reason", flat=True
        )
    )
    assert reasons == {""}, reasons


# ---------- 5-Y2: الاتصال يُغلق قبل انتهاء العدّ ----------


def _spy_order(monkeypatch, end_name):
    """قاعدة الاختبار في الذاكرة لا يغلقها Django فعلاً (`sqlite3.DatabaseWrapper.close`)، فيُثبَت
    الترتيب: إغلاق اتصال الطلب ثم إنهاء عدّه. القاعدة الحقيقية ملف فيُغلق."""
    events = []
    conn = connections["default"]
    real_close, real_end = conn.close, getattr(runtime, end_name)

    def close():
        events.append("close")
        real_close()

    def end():
        events.append("end")
        real_end()

    monkeypatch.setattr(conn, "close", close)
    monkeypatch.setattr(runtime, end_name, end)
    return events


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("method", ["get", "post"])
def test_request_connection_is_closed_before_its_count_ends(monkeypatch, method):
    events = _spy_order(monkeypatch, "end_read" if method == "get" else "end_write")

    def view(request):
        with connection.cursor() as cur:  # الطلب يفتح اتصالاً كما تفعل العروض
            cur.execute("SELECT 1")
        return JsonResponse({})

    gate = WriteGateMiddleware(view)
    rf = RequestFactory()
    if method == "get":
        req = rf.get("/api/x/")
    else:
        req = rf.post("/api/x/", data="{}", content_type="application/json")
    gate(req)
    assert events[-2:] == ["close", "end"], events  # كان العدّ ينتهي والاتصال مفتوح


def test_health_requests_are_counted_like_any_other():
    seen = {}

    def view(request):
        seen["counted"] = len(runtime._reads_by_thread.get(threading.get_ident(), []))
        return JsonResponse({})

    WriteGateMiddleware(view)(RequestFactory().get("/health/"))
    assert seen["counted"] == 1
    assert runtime.reads_in_flight_elsewhere() == 0


@pytest.mark.django_db(transaction=True)
def test_alert_cycle_closes_its_connection_before_its_count_ends(monkeypatch):
    events = _spy_order(monkeypatch, "end_write")
    from backend.alerts import engine

    def cycle():
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        return {"ok": True}

    monkeypatch.setattr(scheduler, "should_run", lambda: True)
    monkeypatch.setattr(engine, "run_cycle", cycle)
    scheduler.tick()
    # الدورة تبدأ بإغلاق أيضاً؛ المهم ما بعد العدّ: آخر حدث إنهاء العدّ، وقبله إغلاق
    assert events[-2:] == ["close", "end"], events


def test_rejected_and_ok_requests_leave_no_count_behind(base):
    c = _client()
    _send(c, "post", "/api/suppliers/", {"name": f"م{uuid.uuid4().hex[:4]}"})
    c.get("/health/")
    runtime.begin_switch()
    c.get("/api/status/")
    runtime.end_switch()
    assert runtime.writes_in_flight() == 0 and runtime.reads_in_flight_elsewhere() == 0
    assert not runtime._reads_by_thread and not runtime._writes_by_thread
