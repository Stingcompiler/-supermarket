# N-035 (3-AA1): كـ`0006` لكن بندَ الشراء الذي استُنفدت كميته **بوحدة الشراء** مستنفدٌ ولو نقصت
# كميته الأساسية غرامات. ترحيل جديد (0006 لا يُعدَّل في مكانه).
#
# موزون بوحدة شراء معاملها ليس من مضاعفات 1000 (شوال 777 غ) رُدّ كله بوحدة الشراء في أقدم الإصدارات:
# 0002 اشتق الأساسية بالتقريب لأسفل (نصف شوال ← 388 لا 388.5) فبدا البند ناقصاً غرامات، و0006 عدّه
# «مفتوحاً» ونقل فرقه هو إلى بند آخر، فبعد استنفاد الآخر بقي المورد دائناً ولا يُرد الغرام الباقي من
# الواجهة (وحدة الشراء وحدها). هنا: متى بلغ مجموع الكميات المعروضة بوحدة الشراء كمية البند، عُدَّ
# المردود كله (كما تفعل الشيفرة الحالية بـ«كل ما بقي بوحدة الشراء»، 3-W2) فتكتمل حصته بإجماليه
# ويُغلق.
# الكمية المعروضة لا تزيد عن المدخَل قط (تُقرَّب لأسفل) فلا يُعلن الاستنفاد كذباً على بند مفتوح.

import importlib

from django.db import migrations

M6 = "backend.purchases.migrations.0006_purchase_return_line_amount_rebalance"


def _m6():
    return importlib.import_module(M6)


def rebalance(apps) -> int:
    """كـ`0006.rebalance` بقاعدة الاستنفاد بوحدة الشراء؛ يعيد عدد السطور التي تغيّرت."""
    Line = apps.get_model("purchases", "PurchaseReturnLine")
    rows = list(
        Line.objects.filter(purchase_return__status="posted")
        .select_related("purchase_return", "purchase_line")
        .order_by("purchase_return__sequence", "purchase_return__created_at", "id")
    )
    by_purchase: dict = {}
    for rl in rows:
        by_purchase.setdefault(rl.purchase_line.purchase_id, []).append(rl)
    return sum(_rebalance_purchase(prows) for prows in by_purchase.values())


def _rebalance_purchase(prows: list) -> int:
    m6 = _m6()
    returns: dict = {}
    for rl in prows:
        ret, groups = returns.setdefault(rl.purchase_return_id, (rl.purchase_return, {}))
        groups.setdefault(rl.purchase_line_id, []).append(rl)
    lines: dict = {}
    returned: dict = {}  # بالأساسية
    shown: dict = {}  # بوحدة الشراء كما عُرض
    want: dict = {}
    last_row: dict = {}
    money = 0
    for ret, groups in returns.values():
        money += ret.total or 0
        for pl_id, rls in groups.items():
            pl = rls[0].purchase_line
            lines[pl_id] = pl
            full = pl.qty_milli * pl.unit_factor_milli // m6.MILLI
            total = m6._line_total(pl)
            before = returned.get(pl_id, 0)
            after = before + sum(m6._base(rl) for rl in rls)
            shown[pl_id] = shown.get(pl_id, 0) + sum(rl.qty_milli or 0 for rl in rls)
            if pl.qty_milli and shown[pl_id] >= pl.qty_milli:
                after = max(after, full)  # استُنفد بوحدة الشراء: المردود كله (3-AA1)
            want[(ret.pk, pl_id)] = m6._cum(total, min(after, full), full) - m6._cum(
                total, min(before, full), full
            )
            returned[pl_id] = after
            last_row[pl_id] = rls[0]
    ideal = {pl_id: 0 for pl_id in lines}
    for (_ret_id, pl_id), amount in want.items():
        ideal[pl_id] += amount
    residual = money - sum(ideal.values())
    open_lines, exhausted = [], []
    for pl_id, pl in lines.items():
        full = pl.qty_milli * pl.unit_factor_milli // m6.MILLI
        total = m6._line_total(pl)
        if returned[pl_id] < full:
            capacity = total - ideal[pl_id] if residual > 0 else ideal[pl_id]
            open_lines.append((pl_id, max(capacity, 0), total))
        else:
            exhausted.append((pl_id, 0, total))
    alloc = m6._allocate(residual, open_lines, exhausted) if residual else {}
    changed = 0
    for ret, groups in returns.values():
        for pl_id, rls in groups.items():
            amount = want[(ret.pk, pl_id)]
            if rls[0] is last_row[pl_id]:
                amount += alloc.get(pl_id, 0)
            for i, rl in enumerate(rls):
                target = amount if i == 0 else 0
                if rl.amount != target:
                    rl.amount = target
                    rl.save(update_fields=["amount"])
                    changed += 1
    return changed


def forwards(apps, schema_editor):
    rebalance(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("purchases", "0006_purchase_return_line_amount_rebalance"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
