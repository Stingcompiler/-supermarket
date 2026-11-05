# N-024 (3-V1): ما قُيِّد للمورد عن كل بند مرتجع. المعتمد القائم يُملأ بالصيغة التي حُسب بها آنذاك
# (تراكمية بوحدة الشراء)، ومجموع بنود كل مرتجع يُضبط على قيمته المقيَّدة فعلاً.

from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models


def _cum(total: int, qty: int, line_qty: int) -> int:
    return int((Decimal(total) * qty / line_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fill_amounts(apps, schema_editor):
    Return = apps.get_model("purchases", "PurchaseReturn")
    returned_pu: dict = {}
    for ret in Return.objects.filter(status="posted").order_by("sequence", "created_at"):
        groups: dict = {}
        for rl in ret.lines.select_related("purchase_line").order_by("id"):
            groups.setdefault(rl.purchase_line_id, [rl.purchase_line, [], 0])
            groups[rl.purchase_line_id][1].append(rl)
            groups[rl.purchase_line_id][2] += rl.qty_milli
        amounts = []
        for pl, lines, wanted in groups.values():
            already = returned_pu.get(pl.id, 0)
            total = pl.total or 0
            est = _cum(total, already + wanted, pl.qty_milli) - _cum(total, already, pl.qty_milli)
            returned_pu[pl.id] = already + wanted
            amounts.append([lines, est])
        if amounts:
            amounts[0][1] += ret.total - sum(a for _, a in amounts)  # المقيَّد فعلاً
        for lines, amount in amounts:
            for i, rl in enumerate(lines):
                rl.amount = amount if i == 0 else 0
                rl.save(update_fields=["amount"])


class Migration(migrations.Migration):
    dependencies = [
        ("purchases", "0002_purchase_return_base_qty"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchasereturnline",
            name="amount",
            field=models.BigIntegerField(default=0),
        ),
        migrations.RunPython(fill_amounts, migrations.RunPython.noop),
    ]
