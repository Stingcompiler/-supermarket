"""N-027 (إعادة المراجعة السابعة لبوابتَي 3 و5، 2026-11-06). كُتبت لتفشل قبل الإصلاح.

3-W4 سبب مرتجع الشراء `null` أو ليس نصاً لا يصير النص «None» فيجتاز «السبب إلزامي»؛
5-W3 بعد توقف حقيقي (التبديل قائم وإعادة التشغيل مطلوبة) تُخدم الصفحة ومسارات الواجهة لتعرض
رسالة «أعد التشغيل»، و`/api/` يرد `restart_required` لا `restore_in_progress`.
"""

import pytest

from backend.core import runtime
from backend.purchases.models import PurchaseReturn
from backend.services import posting as P
from tests.test_n023 import _client, _send
from tests.test_review_rr_fixes import _purchase

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clean_flags():
    yield
    runtime.end_switch()
    runtime.resume_writes()


@pytest.mark.parametrize("reason", [None, ["تالف"], {"x": 1}, 5, "   "])
def test_purchase_return_reason_must_be_a_non_empty_string(base, reason):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    r = _send(
        _client(),
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": str(p.id),
            "reason": reason,
            "lines": [{"purchase_line_id": str(pl.id), "qty_milli": 1_000}],
        },
    )
    assert r.status_code == 422, (reason, r.content)
    assert "السبب" in r.json()["detail"] or "سبب" in r.json()["detail"]
    assert not PurchaseReturn.objects.exists()


def test_page_loads_after_a_real_halt_and_the_api_asks_for_a_restart(base):
    c = _client()
    runtime.begin_switch()  # التوقف الحقيقي: النافذة تبقى مغلقة
    runtime.require_restart()
    for path in ("/", "/sales", "/pos"):
        r = c.get(path)
        assert r.status_code != 503, (path, r.status_code)
    r = c.get("/api/status/")
    assert r.status_code == 503 and r.json()["error"] == "restart_required"
    assert c.get("/health/").json()["db_ok"] is False  # لا اتصال يُفتح


def test_a_switch_in_progress_without_a_halt_still_blocks_everything(base):
    c = _client()
    runtime.begin_switch()
    assert c.get("/").json()["error"] == "restore_in_progress"
    assert c.get("/api/status/").json()["error"] == "restore_in_progress"


# ---------- N-029: بقية 3-X4 ورسالة الرفض أثناء انتظار الاستعادة ----------


@pytest.mark.parametrize("reason", ["​", "​ ‌﻿", "⁠ ", " "])
def test_purchase_return_reason_of_invisible_characters_is_refused(base, reason):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    r = _send(
        _client(),
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": str(p.id),
            "reason": reason,
            "lines": [{"purchase_line_id": str(pl.id), "qty_milli": 1_000}],
        },
    )
    assert r.status_code == 422, (repr(reason), r.content)
    assert not PurchaseReturn.objects.exists()


def test_a_visible_reason_with_invisible_padding_is_kept_trimmed(base):
    owner, sugar, carton = base["users"]["owner"], base["sugar"], base["sugar_carton"]
    p = _purchase(base, [(sugar, carton, 1_000, 12_000)])
    P.post_purchase(owner, p.id, "pur")
    pl = p.lines.get()
    r = _send(
        _client(),
        "post",
        "/api/purchase-returns/",
        {
            "purchase_id": str(p.id),
            "reason": "​ تالف ​",
            "lines": [{"purchase_line_id": str(pl.id), "qty_milli": 1_000}],
        },
    )
    assert r.status_code == 201, r.content
    assert PurchaseReturn.objects.get().reason == "تالف"


def test_writes_rejected_while_a_restore_waits_say_restore_in_progress(base):
    c = _client()
    runtime.stop_accepting_writes()
    runtime.begin_switch()  # ترتيب restore_live: النافذة تُغلق ثم يُنتظر الجاري
    r = _send(c, "post", "/api/suppliers/", {"name": "x"})
    assert r.status_code == 503 and r.json()["error"] == "restore_in_progress", r.content
