# N-024 (3-V1): ما قُيِّد للمورد عن كل بند مرتجع. المعتمد القائم يُملأ بالصيغة التي حُسب بها آنذاك
# (تراكمية بوحدة الشراء)، ومجموع بنود كل مرتجع يُضبط على قيمته المقيَّدة فعلاً.

from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations, models


def _cum(total: int, qty: int, line_qty: int) -> int:
    return int((Decimal(total) * qty / line_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fill_amounts(apps, schema_editor):
    """كل مرتجع معتمد يُملأ بالصيغة التي سُعِّر بها فعلاً: قبل D-142 تراكمية بوحدة الشراء، وبعدها
    تراكمية بالوحدة الأساسية؛ الصيغة التي مجموع بنودها يساوي قيمته المقيَّدة هي صيغته (N-026، 3-W1).
    إن لم تطابق أيٌّ (قيمة عُدِّلت يدوياً) اعتُمدت الأساسية ووُضع الفرق على أكبر بند."""
    Return = apps.get_model("purchases", "PurchaseReturn")
    returned_pu: dict = {}
    returned_base: dict = {}
    for ret in Return.objects.filter(status="posted").order_by("sequence", "created_at"):
        groups: dict = {}
        for rl in ret.lines.select_related("purchase_line").order_by("id"):
            pl = rl.purchase_line
            base = (
                rl.base_qty_milli
                if rl.base_qty_milli is not None
                else rl.qty_milli * pl.unit_factor_milli // 1000
            )
            g = groups.setdefault(rl.purchase_line_id, [pl, [], 0, 0])
            g[1].append(rl)
            g[2] += rl.qty_milli
            g[3] += base
        est_pu, est_base = [], []
        for pl, _lines, wanted_pu, wanted_base in groups.values():
            total = pl.total or 0
            full_base = pl.qty_milli * pl.unit_factor_milli // 1000
            a_pu, a_base = returned_pu.get(pl.id, 0), returned_base.get(pl.id, 0)
            est_pu.append(
                _cum(total, a_pu + wanted_pu, pl.qty_milli) - _cum(total, a_pu, pl.qty_milli)
            )
            est_base.append(
                (_cum(total, a_base + wanted_base, full_base) - _cum(total, a_base, full_base))
                if full_base
                else 0
            )
            returned_pu[pl.id] = a_pu + wanted_pu
            returned_base[pl.id] = a_base + wanted_base
        if sum(est_base) == ret.total:
            amounts = est_base
        elif sum(est_pu) == ret.total:
            amounts = est_pu
        else:
            amounts = list(est_base)
            if amounts:
                biggest = max(range(len(amounts)), key=lambda k: amounts[k])
                amounts[biggest] += ret.total - sum(amounts)  # المقيَّد فعلاً
        for (_pl, lines, _pu, _base), amount in zip(groups.values(), amounts):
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
