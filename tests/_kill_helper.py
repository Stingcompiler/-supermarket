"""يُشغَّل في عملية فرعية على قاعدة ملف حقيقية (RAF_DATA_DIR).

setup   : ترحيل + بيانات أساسية + وردية + مخزون 10 وحدات
kill    : يبدأ اعتماد بيع ويقتل العملية قبل الالتزام
post    : اعتماد البيع نفسه بنفس المفتاح (بعد القتل يجب أن ينجح)
report  : يطبع JSON بعدد الفواتير والحركات وسجلات التكرار ورصيد المخزون
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402

from backend.accounts.models import Role, RoleCode, User  # noqa: E402
from backend.cash.models import Shift  # noqa: E402
from backend.catalog.models import Product, Unit  # noqa: E402
from backend.core.models import IdempotencyRecord, Store  # noqa: E402
from backend.inventory.models import StockBalance, StockMovement  # noqa: E402
from backend.sales.models import Sale  # noqa: E402
from backend.services import _tx, posting  # noqa: E402

KEY = "kill-sale-1"


def setup():
    call_command("migrate", interactive=False, verbosity=0)
    Store.objects.create(name="s", kdf_salt=os.urandom(16))
    for code, label in RoleCode.choices:
        Role.objects.create(code=code, name_ar=label, name_en=code)
    owner = User.objects.create_user("owner", "o", Role.objects.get(code="owner"), "pw")
    unit = Unit.objects.create(code="pc", name_ar="عبوة")
    p = Product.objects.create(sku="P", name_ar="صنف", base_unit=unit, sale_price=1_500)
    posting.post_opening_stock(owner, p.id, 10_000, 1_000_000, "op")
    posting.open_shift(owner, 0, "shf")


def _sale(actor_hook=None):
    owner = User.objects.get(username="owner")
    shift = Shift.objects.get()
    p = Product.objects.get(sku="P")
    if actor_hook:
        _tx.HOOKS["before_commit"] = actor_hook
    data = posting.SaleInput(
        shift_id=str(shift.id),
        lines=[posting.LineInput(product_id=str(p.id), qty_milli=3_000)],
        payments=[posting.PaymentInput(method="cash", amount=4_500)],
    )
    return posting.post_sale(owner, data, KEY)


def report():
    bal = StockBalance.objects.get()
    print(
        json.dumps(
            {
                "sales": Sale.objects.count(),
                "movements": StockMovement.objects.exclude(kind="opening").count(),
                "idempotency": IdempotencyRecord.objects.filter(key=KEY).count(),
                "qty": bal.qty_milli,
            }
        )
    )


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "setup":
        setup()
    elif cmd == "kill":
        _sale(lambda: os._exit(9))
    elif cmd == "post":
        res = _sale()
        print(json.dumps({"replayed": res.replayed}))
    elif cmd == "report":
        report()
