"""سيناريو بوابة المرحلة 2 على قاعدة ملف حقيقية (يُشغَّل في عملية فرعية).

run <backup_dir>  : متجر → مالك → صنف → عميل → رصيد افتتاحي → وردية → بيع مختلط → سداد جزئي
                    → إغلاق وردية → نسخة؛ يطبع JSON بالأرقام ومسار النسخة
mutate            : بيع إضافي بعد النسخة (ليُستعاد ما قبله)
restore <archive> : restore_live بالعبارة؛ يطبع نتيجة الحدث
report            : الأرقام الحالية (مخزون، دين، نقد، عدد الفواتير) + rebuild --check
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
from backend.backup import archive, crypto, restore  # noqa: E402
from backend.backup.models import RestoreEvent  # noqa: E402
from backend.cash.models import Shift, ShiftStatus  # noqa: E402
from backend.catalog.models import Product, Unit  # noqa: E402
from backend.core.management.commands.rebuild_balances import rebuild  # noqa: E402
from backend.core.models import Store  # noqa: E402
from backend.inventory.models import StockBalance  # noqa: E402
from backend.ledger.position import compute_position  # noqa: E402
from backend.parties.models import Customer  # noqa: E402
from backend.sales.models import Sale  # noqa: E402
from backend.services import posting  # noqa: E402

PHRASE = "legal winner thank year wave sausage worth useful legal winner thank yellow"


def run(backup_dir: str) -> dict:
    call_command("migrate", interactive=False, verbosity=0)
    store = Store.objects.create(
        name="بقالة النيل", kdf_salt=crypto.new_salt(), setup_completed=True
    )
    for code, label in RoleCode.choices:
        Role.objects.create(code=code, name_ar=label, name_en=code)
    owner = User.objects.create_user("owner", "المالك", Role.objects.get(code="owner"), "pw")
    cashier = User.objects.create_user("cash", "الكاشير", Role.objects.get(code="cashier"), "pw")
    unit = Unit.objects.create(code="pc", name_ar="عبوة")
    sugar = Product.objects.create(sku="SUG", name_ar="سكر", base_unit=unit, sale_price=1_500)
    customer = Customer.objects.create(name="أحمد", credit_allowed=True, credit_limit=10_000)

    posting.post_opening_stock(owner, sugar.id, 20_000, 1_000_000, "op-1")  # 20 وحدة بتكلفة 1,000
    shift = Shift.objects.get(pk=posting.open_shift(cashier, 5_000, "shf-1").document_id)
    posting.post_sale(
        cashier,
        posting.SaleInput(
            shift_id=str(shift.id),
            lines=[posting.LineInput(product_id=str(sugar.id), qty_milli=6_000)],  # 9,000
            payments=[
                posting.PaymentInput(method="cash", amount=4_000),
                posting.PaymentInput(method="credit", amount=5_000),
            ],
            customer_id=str(customer.id),
        ),
        "sale-1",
    )
    posting.post_receipt(cashier, customer.id, 2_000, "cash", "rct-1", shift_id=shift.id)
    close = posting.close_shift(cashier, shift.id, 11_000, "close-1")  # 5,000 + 4,000 + 2,000
    key = crypto.derive_key(PHRASE, bytes(store.kdf_salt))
    crypto.store_device_key(store.id, key)
    art = archive.create_backup(
        Path(backup_dir), key, store=store, trigger="shift_close", actor=cashier
    )
    return {**report(), "archive": art.path, "expected_cash": close.result["expected_cash"]}


def mutate() -> dict:
    owner = User.objects.get(username="owner")
    sugar = Product.objects.get(sku="SUG")
    shift = Shift.objects.get(pk=posting.open_shift(owner, 0, "shf-2").document_id)
    posting.post_sale(
        owner,
        posting.SaleInput(
            shift_id=str(shift.id),
            lines=[posting.LineInput(product_id=str(sugar.id), qty_milli=4_000)],
            payments=[posting.PaymentInput(method="cash", amount=6_000)],
        ),
        "sale-2",
    )
    return report()


def do_restore(path: str) -> dict:
    m = restore.inspect(Path(path))
    key = restore.key_from_phrase(m, PHRASE)
    owner = User.objects.get(username="owner")
    event = restore.restore_live(Path(path), key, performed_by=owner)
    return {
        "result": event.result,
        "safety_exists": Path(event.safety_copy_path).is_file(),
        "events": RestoreEvent.objects.count(),
    }


def report() -> dict:
    customer = Customer.objects.get()
    pos = compute_position(customer.id)
    bal = StockBalance.objects.get()
    shifts = Shift.objects.order_by("sequence")
    return {
        "sales": Sale.objects.count(),
        "stock_qty": bal.qty_milli,
        "avg_cost": bal.avg_cost_milli,
        "debt": pos.receivable,
        "customer_cached_debt": customer.receivable_balance,
        "shifts": [
            (s.number, s.status, s.close.counted_cash if s.status == ShiftStatus.CLOSED else None)
            for s in shifts
        ],
        "rebuild_ok": rebuild(apply=False)["ok"],
    }


if __name__ == "__main__":
    cmd = sys.argv[1]
    out = {
        "run": lambda: run(sys.argv[2]),
        "mutate": mutate,
        "restore": lambda: do_restore(sys.argv[2]),
        "report": report,
    }[cmd]()
    print(json.dumps(out, ensure_ascii=False, default=str))
