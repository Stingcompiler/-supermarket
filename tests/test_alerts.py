"""المرحلة 5: التنبيهات والأصوات (أمر العمل القسم 8 والقسم 11)."""

import base64
import datetime as dt
import os

import pytest
from django.test import Client
from django.utils import timezone

from backend.alerts import engine, scheduler
from backend.alerts.models import AlertOccurrence, AlertReadState, SoundAsset
from backend.api.auth import set_pin
from backend.backup import crypto
from backend.backup.models import BackupJob, JobStatus
from backend.core import runtime
from backend.services import posting
from tests.conftest import TEST_BOOT_SECRET

pytestmark = pytest.mark.django_db

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28
OGG = b"OggS" + b"\x00" * 40


def _client(username, **cred):
    c = Client()
    c.get("/", {"boot": TEST_BOOT_SECRET})
    r = c.post("/api/auth/login/", {"username": username, **cred}, content_type="application/json")
    assert r.status_code == 200, r.content
    return c


def _do(c, method, url, body=None, key=None):
    headers = {"Idempotency-Key": key} if key else {}
    return getattr(c, method)(url, body or {}, content_type="application/json", headers=headers)


@pytest.fixture
def world(base):
    for u, pin in (("cashier", "1111"), ("manager", "2222")):
        set_pin(base["users"][u], pin)
        base["users"][u].save()
    sugar = base["sugar"]
    sugar.reorder_level_milli = 5_000
    sugar.save()
    posting.post_opening_stock(base["users"]["owner"], sugar.id, 4_000, 1_000_000, "op")
    return {
        **base,
        "owner_c": _client("owner", password="pw-owner"),
        "manager_c": _client("manager", pin="2222"),
        "cashier_c": _client("cashier", pin="1111"),
    }


def _active(rule):
    return AlertOccurrence.objects.filter(rule_id=rule, resolved_at__isnull=True)


# ---------- بوابة: تنبيه مستمر عبر 10 دورات = occurrence واحد وصوت واحد ----------


def test_gate_persistent_alert_ten_cycles_one_occurrence_one_sound(world):
    c = world["manager_c"]
    cursor = c.get("/api/alerts/feed/").json()["cursor"]  # أول استطلاع: لا صوت
    sounds_played = 0
    for _ in range(10):
        engine.run_cycle(free_bytes=10**12)
        feed = c.get("/api/alerts/feed/", {"after": cursor}).json()
        if feed["announce"] and feed["announce"]["sound"]:
            sounds_played += 1
        cursor = feed["cursor"]
    occ = AlertOccurrence.objects.filter(rule_id="low_stock")
    assert occ.count() == 1
    assert occ.get().seen_count == 10
    assert sounds_played == 1


def test_several_new_alerts_one_sound_at_highest_level(world):
    c = world["owner_c"]
    cursor = c.get("/api/alerts/feed/").json()["cursor"]
    engine.run_cycle(free_bytes=1)  # قرص ممتلئ (مانع) + انخفاض مخزون (متابعة) معاً
    feed = c.get("/api/alerts/feed/", {"after": cursor}).json()
    assert feed["announce"]["count"] >= 2
    assert feed["announce"]["level"] == "blocking"
    assert feed["announce"]["sound"]["url"] == "/api/sounds/builtin/blocking/"
    assert [b["rule"] for b in feed["blocking"]] == ["disk_low"]


def test_auto_resolve_when_cause_disappears_and_recur_is_new(world):
    engine.run_cycle(free_bytes=10**12)
    first = _active("low_stock").get()
    posting.post_opening_stock(world["users"]["owner"], world["sugar"].id, 10_000, 1_000_000, "op2")
    engine.run_cycle(free_bytes=10**12)
    first.refresh_from_db()
    assert first.resolved_at is not None and first.resolution == "auto"
    assert not _active("low_stock").exists()
    world["sugar"].reorder_level_milli = 50_000
    world["sugar"].save()
    engine.run_cycle(free_bytes=10**12)
    again = _active("low_stock").get()
    assert again.pk != first.pk and again.announce_seq > first.announce_seq


def test_read_is_not_resolved(world):
    engine.run_cycle(free_bytes=10**12)
    c = world["manager_c"]
    occ = _active("low_stock").get()
    assert _do(c, "post", f"/api/alerts/{occ.id}/read/").status_code == 200
    occ.refresh_from_db()
    assert occ.resolved_at is None
    assert AlertReadState.objects.filter(occurrence=occ, user=world["users"]["manager"]).exists()
    feed = c.get("/api/alerts/feed/").json()
    assert feed["active"] >= 1 and feed["unread"] == feed["active"] - 1


def test_visibility_follows_rule_roles(world):
    engine.run_cycle(free_bytes=10**12)
    cashier_items = world["cashier_c"].get("/api/alerts/").json()["items"]
    assert all(i["rule"] != "low_stock" for i in cashier_items)
    manager_items = world["manager_c"].get("/api/alerts/").json()["items"]
    assert any(i["rule"] == "low_stock" for i in manager_items)


def test_low_stock_checked_after_sale(world):
    sugar = world["sugar"]
    posting.post_opening_stock(world["users"]["owner"], sugar.id, 10_000, 1_000_000, "op3")
    c = world["owner_c"]
    _do(c, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    assert not _active("low_stock").exists()
    r = _do(
        c,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(sugar.id), "qty_milli": 10_000}],
            "payments": [{"method": "cash", "amount": 15_000}],
        },
        key="s1",
    )
    assert r.status_code == 201, r.json()
    assert _active("low_stock").filter(subject_id=str(sugar.id)).exists()


def test_debt_due_alert(world):
    owner = world["users"]["owner"]
    posting.post_opening_stock(owner, world["sugar"].id, 10_000, 1_000_000, "op4")
    c = world["owner_c"]
    _do(c, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    r = _do(
        c,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 2_000}],
            "payments": [{"method": "credit", "amount": 3_000}],
            "customer_id": str(world["customer"].id),
        },
        key="s1",
    )
    assert r.status_code == 201, r.json()
    engine.run_cycle(free_bytes=10**12)
    assert not _active("debt_due").exists()  # لم يستحق بعد
    later = timezone.now() + dt.timedelta(days=40)
    engine.run_cycle(later, free_bytes=10**12)
    occ = _active("debt_due").get()
    assert occ.subject_id == str(world["customer"].id) and occ.detail["overdue"] == 3_000


def test_shift_variance_needs_supervisor_approval(world):
    cashier = world["cashier_c"]
    sh = _do(cashier, "post", "/api/shift/open/", {"opening_cash": 1_000}, key="sh").json()
    r = _do(
        cashier,
        "post",
        f"/api/shift/{sh['shift']['id']}/close/",
        {"counted_cash": 900, "reason": "نقص فكة"},
        key="close",
    )
    assert r.status_code == 200, r.json()
    occ = _active("shift_variance").get()
    assert occ.level == "approval" and occ.detail["difference"] == -100
    # الكاشير الذي أغلق يرى التنبيه لكنه لا يوافق عليه
    assert any(i["id"] == str(occ.id) for i in cashier.get("/api/alerts/").json()["items"])
    assert _do(cashier, "post", f"/api/alerts/{occ.id}/approve/").status_code == 403
    ok = _do(world["manager_c"], "post", f"/api/alerts/{occ.id}/approve/", {"note": "مقبول"})
    assert ok.status_code == 200
    occ.refresh_from_db()
    assert occ.resolution == "approved" and occ.resolved_by == world["users"]["manager"]
    again = _do(world["owner_c"], "post", f"/api/alerts/{occ.id}/approve/")
    assert again.status_code == 409


def test_credit_over_limit_recorded_with_approver(world):
    owner = world["users"]["owner"]
    posting.post_opening_stock(owner, world["sugar"].id, 20_000, 1_000_000, "op5")
    cashier = world["cashier_c"]
    _do(cashier, "post", "/api/shift/open/", {"opening_cash": 0}, key="sh")
    r = _do(
        cashier,
        "post",
        "/api/sales/",
        {
            "lines": [{"product_id": str(world["sugar"].id), "qty_milli": 10_000}],
            "payments": [{"method": "credit", "amount": 15_000}],
            "customer_id": str(world["customer"].id),
            "supervisor": {"username": "manager", "pin": "2222"},
        },
        key="s1",
    )
    assert r.status_code == 201, r.json()
    occ = AlertOccurrence.objects.get(rule_id="credit_over_limit")
    assert occ.resolution == "event" and occ.resolved_by == world["users"]["manager"]
    assert occ.detail["debt_after"] == 15_000 and occ.detail["credit_limit"] == 10_000


def test_backup_failed_then_resolved_by_success(world, monkeypatch):
    from backend.api import views_backup
    from backend.backup.errors import BackupError

    crypto.store_device_key(world["store"].id, os.urandom(32))
    monkeypatch.setattr(views_backup.volumes, "resolve", lambda vid: None)
    with pytest.raises(BackupError):
        views_backup.run_backup(world["users"]["manager"], "VOL-1", "manual")
    job = BackupJob.objects.get(destination_volume_id="VOL-1")
    assert job.status == JobStatus.FAILED and "غير متصلة" in job.error
    occ = _active("backup_failed").get()
    assert occ.subject_id == "VOL-1" and occ.target_user == world["users"]["manager"]
    ok = BackupJob.objects.create(
        trigger="manual",
        destination_dir="/x",
        destination_volume_id="VOL-1",
        started_by=world["users"]["manager"],
        status=JobStatus.SUCCEEDED,
    )
    engine.on_backup_job(ok)
    occ.refresh_from_db()
    assert occ.resolved_at is not None
    done = AlertOccurrence.objects.get(rule_id="backup_done")
    assert done.target_user == world["users"]["manager"] and done.level == "info"


def test_backup_late_alert(world):
    now = timezone.now() + dt.timedelta(hours=30)
    engine.run_cycle(now, free_bytes=10**12)
    assert _active("backup_late").exists()


def test_scheduler_tick_skips_before_setup_and_in_reader(db, base):
    base["store"].setup_completed = False
    base["store"].save()
    assert scheduler.tick() is None
    base["store"].setup_completed = True
    base["store"].save()
    assert scheduler.tick() is not None
    runtime.stop_accepting_writes()
    try:
        assert scheduler.tick() is None
    finally:
        runtime.resume_writes()


def test_scheduler_thread_runs_compensating_check(world):
    s = scheduler.Scheduler(interval=3600)
    calls = []
    orig = scheduler.tick
    scheduler.tick = lambda: calls.append(1)
    try:
        s.start()
        s.stop()
    finally:
        scheduler.tick = orig
    assert calls == [1]


# ---------- الأصوات ----------


def test_cashier_cannot_change_global_sound(world):
    r = _do(world["cashier_c"], "put", "/api/sounds/levels/info/", {"volume": 10})
    assert r.status_code == 403
    imp = _do(
        world["cashier_c"],
        "post",
        "/api/sounds/import/",
        {"name": "x", "data_base64": base64.b64encode(WAV).decode()},
    )
    assert imp.status_code == 403


def test_manager_imports_and_assigns_sound_with_fallback(world, tmp_path):
    c = world["manager_c"]
    r = _do(
        c,
        "post",
        "/api/sounds/import/",
        {"name": "جرس", "data_base64": base64.b64encode(OGG).decode()},
    )
    assert r.status_code == 201, r.json()
    asset = SoundAsset.objects.get(pk=r.json()["id"])
    assert asset.content_type == "audio/ogg" and asset.file.startswith("sounds/")
    put = _do(c, "put", "/api/sounds/levels/follow_up/", {"sound_id": str(asset.id), "volume": 40})
    assert put.status_code == 200 and put.json()["url"] == f"/api/sounds/{asset.id}/file/"
    assert c.get(f"/api/sounds/{asset.id}/file/").status_code == 200
    # تعذّر الملف المخصص → الافتراضي
    from backend.alerts import sounds

    sounds.asset_path(asset).unlink()
    eff = c.get("/api/sounds/").json()["levels"]
    fu = next(level for level in eff if level["level"] == "follow_up")
    assert fu["fell_back"] and fu["url"] == "/api/sounds/builtin/follow_up/"


@pytest.mark.parametrize(
    "payload",
    [b"MZ\x90\x00not-a-sound", b"<svg></svg>", b"", b"ID3" + b"\x00" * 20],
)
def test_fake_sound_file_rejected(world, payload):
    r = _do(
        world["manager_c"],
        "post",
        "/api/sounds/import/",
        {"name": "x.wav", "data_base64": base64.b64encode(payload).decode()},
    )
    assert r.status_code == 422
    assert not SoundAsset.objects.exists()


def test_critical_levels_cannot_be_muted_and_muted_level_is_silent(world):
    c = world["owner_c"]
    assert _do(c, "put", "/api/sounds/levels/blocking/", {"muted": True}).status_code == 422
    assert _do(c, "put", "/api/sounds/levels/follow_up/", {"muted": True}).status_code == 200
    cursor = world["manager_c"].get("/api/alerts/feed/").json()["cursor"]
    engine.run_cycle(free_bytes=10**12)  # انخفاض مخزون فقط (متابعة مكتومة)
    feed = world["manager_c"].get("/api/alerts/feed/", {"after": cursor}).json()
    assert feed["announce"]["level"] == "follow_up" and feed["announce"]["sound"] is None


def test_builtin_sounds_served(world):
    for level in ("blocking", "approval", "follow_up", "info"):
        r = world["cashier_c"].get(f"/api/sounds/builtin/{level}/")
        assert r.status_code == 200
        assert b"".join(r.streaming_content)[:4] == b"RIFF"


def test_reader_mode_alerts_derived_from_copy_without_writes(world):
    c = world["manager_c"]
    runtime.set_mode(runtime.READER, {"backup_id": "b-1", "data_as_of": "2026-11-01T10:00:00"})
    try:
        items = c.get("/api/alerts/").json()
        feed = c.get("/api/alerts/feed/").json()
        post = _do(c, "post", "/api/alerts/read-all/")
    finally:
        runtime.set_mode(runtime.STORE)
    assert items["reader"] and feed["reader"]
    rules = {i["rule"] for i in items["items"]}
    assert {"low_stock", "reader_data_age"} <= rules
    assert all(i["from_backup"] for i in items["items"])
    assert post.status_code == 403
    assert not AlertOccurrence.objects.exists()
