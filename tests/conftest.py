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


# ---------- بيانات أساسية للمرحلة 2 ----------


@pytest.fixture
def base(db):
    """متجر، أدوار، مستخدمون (مالك/مدير/كاشير/قارئ)، وحدة، صنفان، عميل آجل."""
    import os

    from backend.accounts.models import Role, RoleCode, User
    from backend.catalog.models import Product, ProductUnit, Unit
    from backend.core.models import Store
    from backend.parties.models import Customer

    store = Store.objects.create(
        name="بقالة الاختبار", kdf_salt=os.urandom(16), setup_completed=True
    )
    roles = {
        code: Role.objects.create(code=code, name_ar=label, name_en=code)
        for code, label in RoleCode.choices
    }
    users = {
        "owner": User.objects.create_user("owner", "المالك", roles["owner"], "pw-owner"),
        "manager": User.objects.create_user("manager", "المدير", roles["manager"], "pw-manager"),
        "cashier": User.objects.create_user("cashier", "الكاشير", roles["cashier"], "pw-cashier"),
        "reports": User.objects.create_user("reports", "القارئ", roles["reports"], "pw-reports"),
    }
    piece = Unit.objects.create(code="pc", name_ar="عبوة", name_en="piece")
    kg = Unit.objects.create(code="kg", name_ar="كجم", name_en="kg")
    carton = Unit.objects.create(code="ctn", name_ar="كرتونة", name_en="carton")
    sugar = Product.objects.create(
        sku="SUG1", name_ar="سكر 1 كجم", base_unit=piece, sale_price=1_500
    )
    sugar_carton = ProductUnit.objects.create(
        product=sugar, unit=carton, factor_milli=12_000, sale_price=17_000
    )
    lentils = Product.objects.create(
        sku="LEN", name_ar="عدس", base_unit=kg, sale_price=2_400, is_weighed=True
    )
    customer = Customer.objects.create(
        name="أحمد", phone="0912345678", credit_allowed=True, credit_limit=10_000, credit_days=30
    )
    return {
        "store": store,
        "roles": roles,
        "users": users,
        "piece": piece,
        "kg": kg,
        "sugar": sugar,
        "sugar_carton": sugar_carton,
        "lentils": lentils,
        "customer": customer,
    }
