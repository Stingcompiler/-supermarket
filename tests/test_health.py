"""الوحدة 1.2: /health/."""

import pytest

from backend.core import runtime

pytestmark = pytest.mark.django_db

FIELDS = {"status", "app_version", "schema_version", "run_id", "db_ok", "data_dir"}


def test_health_ok_without_auth(client):
    resp = client.get("/health/")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == FIELDS
    assert body["status"] == "ok"
    assert body["db_ok"] is True
    assert body["run_id"] == runtime.RUN_ID


def test_run_id_stable_within_run(client):
    first = client.get("/health/").json()["run_id"]
    second = client.get("/health/").json()["run_id"]
    assert first == second and len(first) == 32


def test_health_reports_shutting_down(client):
    runtime.stop_accepting_writes()
    assert client.get("/health/").json()["status"] == "shutting_down"
