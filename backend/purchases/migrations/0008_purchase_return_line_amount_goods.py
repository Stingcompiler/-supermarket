# N-036 (3-AB1، قرار المالك 2026-11-06: غرامات التقريب الباقية في المخزون بضاعة). ترحيل جديد يعيد قاعدة
# 0006 (البند مفتوح حتى تُرد أساسيته كلها) بدل قاعدة 0007 (الاستنفاد بوحدة الشراء)، فرصيد المورد بعد
# الترحيل = قيمة ما بقي في المخزون من بنوده، كما يحسبه الاعتماد الحالي؛ ويُحسِّن توزيع الفرق المقيَّد:
#
# - 0007 كان يقيّد إجمالي البند وغرامات التقريب ما زالت في المخزون (رد جزئي بوحدة الشراء ثم بالأساسية
#   عبر API)، ثم يرد الغرام بصفر، وما اعتُمد كله بالشيفرة الحالية لم يبقَ كما هو. هنا الحصص كما في 0006.
# - ما قُيِّد في مرتجعات **ببند واحد** معلومٌ لبنده بالضبط (قيمة المرتجع كلها له): فرقه عن الصيغة الحالية
#   يُحمل على ذاك البند أولاً إن كان مفتوحاً وضمن سعته (فائضٌ يُقصّ من مرتجعه التالي، 3-T2)، لا على
#   بند آخر لمجرد أن سعته أكبر. ما بقي من الفرق (مرتجعات متعددة البنود) يُوزَّع كما في 0006.
#   مثال: ستة أنصاف شوال قُيِّد عنها إجمالي البند كله قبل 0002 وبقيت 3 غرامات تقريب: الفائض على
#   البند نفسه، فرده بعدها بصفر (قُيِّد سلفاً) ورصيد المورد = قيمة ما بقي من البنود الأخرى.
# - النتيجة دالة في الكميات والقيم المقيَّدة وحدها: إعادة التطبيق لا تغيّر شيئاً.

import importlib

from django.db import migrations

M6 = "backend.purchases.migrations.0006_purchase_return_line_amount_rebalance"


def _m6():
    return importlib.import_module(M6)


def rebalance(apps) -> int:
    """كـ`0006.rebalance` مع تحميل فرق مرتجعات البند الواحد على بندها؛ يعيد عدد السطور التي تغيّرت."""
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
    returned: dict = {}
    want: dict = {}
    last_row: dict = {}
    own: dict = {}  # معرّف البند → فرق ما قُيِّد له في مرتجعات ببند واحد عن الصيغة الحالية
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
            want[(ret.pk, pl_id)] = m6._cum(total, min(after, full), full) - m6._cum(
                total, min(before, full), full
            )
            returned[pl_id] = after
            last_row[pl_id] = rls[0]
        if len(groups) == 1:
            (pl_id,) = groups
            own[pl_id] = own.get(pl_id, 0) + (ret.total or 0) - want[(ret.pk, pl_id)]
    ideal = {pl_id: 0 for pl_id in lines}
    for (_ret_id, pl_id), amount in want.items():
        ideal[pl_id] += amount
    residual = money - sum(ideal.values())
    alloc: dict = {}
    for pl_id, pl in lines.items():  # المرحلة الأولى: فرق البند الواحد على بنده المفتوح
        full = pl.qty_milli * pl.unit_factor_milli // m6.MILLI
        if returned[pl_id] >= full:
            continue
        diff = own.get(pl_id, 0)
        if diff > 0:
            share = min(diff, max(m6._line_total(pl) - ideal[pl_id], 0))
        else:
            share = max(diff, -ideal[pl_id])
        if share:
            alloc[pl_id] = share
    left = residual - sum(alloc.values())
    if left:  # المرحلة الثانية: الباقي بالسعة كما في 0006
        open_lines, exhausted = [], []
        for pl_id, pl in lines.items():
            full = pl.qty_milli * pl.unit_factor_milli // m6.MILLI
            total = m6._line_total(pl)
            credited = ideal[pl_id] + alloc.get(pl_id, 0)
            if returned[pl_id] < full:
                capacity = total - credited if left > 0 else credited
                open_lines.append((pl_id, max(capacity, 0), total))
            else:
                exhausted.append((pl_id, 0, total))
        for pl_id, share in m6._allocate(left, open_lines, exhausted).items():
            alloc[pl_id] = alloc.get(pl_id, 0) + share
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
        ("purchases", "0007_purchase_return_line_amount_pu_exhausted"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
