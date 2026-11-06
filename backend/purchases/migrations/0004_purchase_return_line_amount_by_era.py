# N-028 (3-X1/3-X2/3-X3): إعادة حساب ما قُيِّد لكل بند مرتجع بحسب حقبة اعتماده. ترحيل جديد لأن 0003
# عُدِّل في مكانه فلم تُصحَّح قاعدة طبّقت نسخته الأولى.
#
# الحقبة من `posted_at` مقابل وقت تطبيق الترحيلين في `django_migrations`:
# - بعد 0003: القيمة كتبها الاعتماد نفسه (D-144) ولا تُمس.
# - بين 0002 و0003: شيفرة D-142 سعّرت تراكمياً بالوحدة الأساسية.
# - قبل 0002: إما تراكمية بوحدة الشراء (D-138) أو لكل سطر وحده بـ`line_total` (ما قبلها)؛ لا ترحيل
#   يفصلهما فتُختار الصيغة التي مجموع بنودها يساوي القيمة المقيَّدة (الصيغة الأساسية لا تُجرَّب
#   هنا: تعادلها مع صيغة وحدة الشراء كان يختار التوزيع الخطأ، 3-X1). إن طابقت الصيغتان بتوزيعين
#   مختلفين فُضِّلت تراكمية وحدة الشراء (الأحدث)، وإن لم تطابق أيٌّ وُضع الفرق على أكبر بند.

from decimal import ROUND_HALF_UP, Decimal

from django.db import connection, migrations, models


def _cum(total: int, qty: int, line_qty: int) -> int:
    return int((Decimal(total) * qty / line_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _row(qty: int, unit_cost: int) -> int:
    return int((Decimal(qty) * Decimal(unit_cost) / 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def applied_at(name: str):
    """وقت تطبيق ترحيل من تطبيق المشتريات، أو None إن لم يُطبَّق."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT applied FROM django_migrations WHERE app = %s AND name = %s", ["purchases", name]
        )
        row = cur.fetchone()
    if not row:
        return None
    value = row[0]
    if isinstance(value, str):  # SQLite يعيد النص
        from django.utils.dateparse import parse_datetime

        value = parse_datetime(value)
    if value is not None and value.tzinfo is None:
        from datetime import timezone as _tz

        value = value.replace(tzinfo=_tz.utc)
    return value


def recompute_amounts(apps, t2, t3) -> int:
    """يعيد حساب `amount` للمرتجعات المعتمدة قبل `t3` بحسب حقبتها؛ يعيد عدد المرتجعات التي تغيّرت."""
    Return = apps.get_model("purchases", "PurchaseReturn")
    returned_pu: dict = {}
    returned_base: dict = {}
    changed = 0
    for ret in Return.objects.filter(status="posted").order_by("sequence", "created_at"):
        groups: dict = {}
        for rl in ret.lines.select_related("purchase_line").order_by("id"):
            pl = rl.purchase_line
            base = (
                rl.base_qty_milli
                if rl.base_qty_milli is not None
                else rl.qty_milli * pl.unit_factor_milli // 1000
            )
            g = groups.setdefault(rl.purchase_line_id, [pl, [], 0, 0, 0])
            g[1].append(rl)
            g[2] += rl.qty_milli
            g[3] += base
            g[4] += _row(rl.qty_milli, pl.unit_cost) if pl.total else 0
        est_pu, est_base, est_row = [], [], []
        for pl, _lines, wanted_pu, wanted_base, row_sum in groups.values():
            total = pl.total or 0
            full_base = pl.qty_milli * pl.unit_factor_milli // 1000
            a_pu, a_base = returned_pu.get(pl.id, 0), returned_base.get(pl.id, 0)
            est_pu.append(
                _cum(total, a_pu + wanted_pu, pl.qty_milli) - _cum(total, a_pu, pl.qty_milli)
                if pl.qty_milli
                else 0
            )
            est_base.append(
                (_cum(total, a_base + wanted_base, full_base) - _cum(total, a_base, full_base))
                if full_base
                else 0
            )
            est_row.append(row_sum)
            returned_pu[pl.id] = a_pu + wanted_pu
            returned_base[pl.id] = a_base + wanted_base
        posted_at = ret.posted_at or ret.created_at
        if t3 is not None and posted_at >= t3:
            continue  # قيمته كتبها الاعتماد (D-144 فما بعد)
        if t2 is not None and posted_at >= t2:
            amounts = list(est_base)  # حقبة D-142
        elif sum(est_pu) == ret.total:
            amounts = list(est_pu)  # حقبة D-138
        elif sum(est_row) == ret.total:
            amounts = list(est_row)  # ما قبل D-138
        else:
            amounts = list(est_pu)
        if amounts and sum(amounts) != ret.total:
            biggest = max(range(len(amounts)), key=lambda k: amounts[k])
            amounts[biggest] += ret.total - sum(amounts)  # المقيَّد فعلاً
        touched = False
        for (_pl, lines, *_rest), amount in zip(groups.values(), amounts):
            for i, rl in enumerate(lines):
                want = amount if i == 0 else 0
                if rl.amount != want:
                    rl.amount = want
                    rl.save(update_fields=["amount"])
                    touched = True
        changed += touched
    return changed


def forwards(apps, schema_editor):
    recompute_amounts(
        apps, applied_at("0002_purchase_return_base_qty"), applied_at("0003_purchase_return_line_amount")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("purchases", "0003_purchase_return_line_amount"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
