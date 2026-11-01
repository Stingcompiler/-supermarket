"""إعداد مشترك: مجلد بيانات مؤقت لكل جلسة اختبار، مخزن أسرار في الذاكرة، سر إقلاع معروف.

RAF_DATA_DIR يُضبط قبل استيراد إعدادات Django حتى لا تلمس الاختبارات مجلد البيانات الحقيقي.
"""

import os
import tempfile

_SESSION_DATA = tempfile.mkdtemp(prefix="raf-test-data-")
os.environ["RAF_DATA_DIR"] = _SESSION_DATA
os.environ["RAF_SECRETS_BACKEND"] = "memory"

import pytest  # noqa: E402

TEST_BOOT_SECRET = "test-boot-secret"


@pytest.fixture(autouse=True)
def _boot_secret():
    from backend.core import runtime

    runtime.set_boot_secret(TEST_BOOT_SECRET)
    runtime.resume_writes()
    yield
    runtime.set_boot_secret(TEST_BOOT_SECRET)
    runtime.resume_writes()


@pytest.fixture
def booted_client(client):
    """عميل اختبار حصل على جلسة التشغيل بتقديم سر الإقلاع."""
    resp = client.get("/", {"boot": TEST_BOOT_SECRET})
    assert resp.status_code == 302
    return client
