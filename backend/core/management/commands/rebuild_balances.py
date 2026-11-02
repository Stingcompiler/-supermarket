"""إعادة بناء الأرصدة المشتقة من الحركات ومقارنتها بالمخزَّن.

    manage.py rebuild_balances            # يصحّح ويطبع التقرير
    manage.py rebuild_balances --check    # يقارن فقط؛ رمز الخروج 1 عند أي فرق

الدالة `rebuild()` تُستدعى من الاختبارات بعد كل سيناريو.
"""

import json

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Sum

from backend.core.models import DocumentStatus
from backend.inventory import costing
from backend.inventory.models import StockBalance, StockMovement
from backend.ledger.models import CustomerCredit
from backend.ledger.position import rebuild_receivable_from_allocations
from backend.parties.models import Customer


def _rebuild_stock(apply: bool) -> list[dict]:
    diffs = []
    product_ids = set(StockMovement.objects.values_list("product_id", flat=True)) | set(
        StockBalance.objects.values_list("product_id", flat=True)
    )
    for pid in product_ids:
        bal = costing.Balance(0, 0)
        for m in StockMovement.objects.filter(product_id=pid).order_by("sequence"):
            if m.qty_milli >= 0:
                bal = costing.receive(bal, m.qty_milli, m.cost_milli)
            elif m.kind in ("purchase_return", "adjustment_reversal"):
                bal = costing.remove_at_cost(bal, -m.qty_milli, m.cost_milli)
            else:
                bal, _ = costing.issue(bal, -m.qty_milli, allow_negative=True)
        stored, _ = StockBalance.objects.get_or_create(product_id=pid)
        if (stored.qty_milli, stored.avg_cost_milli) != (bal.qty_milli, bal.avg_cost_milli):
            diffs.append(
                {
                    "product_id": str(pid),
                    "stored": [stored.qty_milli, stored.avg_cost_milli],
                    "rebuilt": [bal.qty_milli, bal.avg_cost_milli],
                }
            )
            if apply:
                stored.qty_milli, stored.avg_cost_milli = bal.qty_milli, bal.avg_cost_milli
                stored.save()
    return diffs


def _rebuild_customers(apply: bool) -> list[dict]:
    diffs = []
    for customer in Customer.objects.all():
        with transaction.atomic():
            sid = transaction.savepoint()
            receivable = rebuild_receivable_from_allocations(customer.id)
            credit = 0
            for c in CustomerCredit.objects.filter(customer=customer).select_related("receipt"):
                expected = 0 if c.receipt.status == DocumentStatus.REVERSED else c.amount
                if c.remaining != expected:
                    c.remaining = expected
                    c.save(update_fields=["remaining"])
                credit += expected
            stored = (customer.receivable_balance, customer.credit_balance)
            if stored != (receivable, credit):
                diffs.append(
                    {
                        "customer_id": str(customer.id),
                        "stored": list(stored),
                        "rebuilt": [receivable, credit],
                    }
                )
            if apply:
                customer.receivable_balance, customer.credit_balance = receivable, credit
                customer.save(update_fields=["receivable_balance", "credit_balance"])
                transaction.savepoint_commit(sid)
            else:
                transaction.savepoint_rollback(sid)
    return diffs


def _rebuild_suppliers(apply: bool) -> list[dict]:
    from backend.ledger.payables import rebuild_remaining
    from backend.parties.models import Supplier

    diffs = []
    for supplier in Supplier.objects.all():
        with transaction.atomic():
            sid = transaction.savepoint()
            payable = rebuild_remaining(supplier.id)
            if supplier.payable_balance != payable:
                diffs.append(
                    {
                        "supplier_id": str(supplier.id),
                        "stored": supplier.payable_balance,
                        "rebuilt": payable,
                    }
                )
            if apply:
                supplier.payable_balance = payable
                supplier.save(update_fields=["payable_balance"])
                transaction.savepoint_commit(sid)
            else:
                transaction.savepoint_rollback(sid)
    return diffs


def rebuild(apply: bool = True) -> dict:
    with transaction.atomic():
        stock = _rebuild_stock(apply)
        customers = _rebuild_customers(apply)
        suppliers = _rebuild_suppliers(apply)
    return {
        "stock_mismatches": stock,
        "customer_mismatches": customers,
        "supplier_mismatches": suppliers,
        "ok": not stock and not customers and not suppliers,
        "movements": StockMovement.objects.count(),
        "credit_total": CustomerCredit.objects.aggregate(s=Sum("remaining"))["s"] or 0,
    }


class Command(BaseCommand):
    help = "إعادة بناء StockBalance وأرصدة العملاء من الحركات"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true", help="مقارنة فقط دون تصحيح")

    def handle(self, *args, **options):
        report = rebuild(apply=not options["check"])
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        if options["check"] and not report["ok"]:
            raise SystemExit(1)
