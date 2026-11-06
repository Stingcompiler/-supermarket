# N-033 (3-Z1–3-Z4): إعادة توزيع ما قُيِّد للمورد على بنود المرتجعات من الحالة النهائية لا من
# تاريخ الحِقب. ترحيل جديد (0004 و0005 لا يُعدَّلان في مكانهما).
#
# ما يهم المال بعد الترحيل شيء واحد: مجموع حصص كل بند شراء (`purchase_returned` في الاعتماد)، فمنه
# يُحسب المرتجع التالي تراكمياً (`purchase_return_amount`) وعنده يُغلق البند بإجماليه بالضبط. أما
# توزيع الحصص داخل كل مرتجع فلا يقرأه شيء، ومحاولة إبقاء مجموعه مساوياً لقيمة المرتجع هي ما جعل
# 0005 يعجز عن بند آخر مرتجعاته القديمة ببند واحد (3-Z2) ويحتاج إلى معرفة الحقبة (3-Z1/3-Z3).
#
# الحساب لكل فاتورة شراء لها مرتجعات معتمدة، بترتيب التسلسل:
# - حصة كل بند في كل مرتجع = الزيادة التراكمية بالصيغة الحالية (إجمالي البند × المردود بالأساسية ÷
#   كله)، كما لو اعتُمدت كل المرتجعات بالشيفرة الحالية من البداية. مجموعها على البند = قيمة ما رُدّ
#   منه بالصيغة الحالية.
# - ما قُيِّد فعلاً (مجموع قيم المرتجعات؛ لا تُمس) قد يزيد أو ينقص عن ذلك ببضعة جنيهات (حِقب سعّرت
#   بوحدة الشراء أو بكل سطر وحده، أو توزيع قديم خاطئ استُنفد عليه بند). الفرق مالٌ قُيِّد، فيُحمل
#   على بند ما زال مفتوحاً: زيادةٌ تُقصّ من مرتجعه التالي (3-T2) ونقصٌ يُضاف إليه، فينتهي كل بند
#   بإجماليه والمورد لا يدين ولا يُدان. ولا يُحمل على بند مستنفد إلا إن لم يبق بند مفتوح (مال
#   قُيِّد عن فاتورة رُدّت كلها: حقيقة لا تُصحَّح).
# - النتيجة دالة في الكميات والقيم المقيَّدة وحدها: إعادة التطبيق لا تغيّر شيئاً، وما اعتُمد كله
#   بالشيفرة الحالية يبقى كما هو.

import logging
from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations

log = logging.getLogger(__name__)
MILLI = 1000


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _cum(total: int, qty: int, full: int) -> int:
    return _round(Decimal(total) * qty / full) if full else 0


def _line_total(pl) -> int:
    if pl.total:
        return pl.total
    return _round(Decimal(pl.qty_milli) * Decimal(pl.unit_cost) / MILLI)


def _base(rl) -> int:
    pl = rl.purchase_line
    return (
        rl.base_qty_milli
        if rl.base_qty_milli is not None
        else rl.qty_milli * pl.unit_factor_milli // MILLI
    )


def _allocate(residual: int, open_lines: list, exhausted: list) -> dict:
    """يوزّع الفرق بين المقيَّد وقيمة المردود على البنود المفتوحة ضمن ما يحتمله كل بند (زيادة: ما
    بقي من إجماليه؛ نقص: ما قُيِّد له)، وما لا يُحتمل على البند الأكبر إجمالاً."""
    alloc: dict = {}
    left = residual
    pool = sorted(open_lines, key=lambda item: -item[1])  # (معرّف البند، السعة، الإجمالي)
    for pl_id, capacity, _total in pool:
        if not left:
            break
        share = min(left, capacity) if left > 0 else max(left, -capacity)
        if share:
            alloc[pl_id] = share
            left -= share
    if left:
        candidates = open_lines or exhausted
        if candidates:
            biggest = max(candidates, key=lambda item: item[2])[0]
            alloc[biggest] = alloc.get(biggest, 0) + left
            log.warning("purchase line %s carries %s credited beyond its value", biggest, left)
    return alloc


def rebalance(apps) -> int:
    """يعيد حساب `amount` لكل سطر مرتجع معتمد من الحالة النهائية؛ يعيد عدد السطور التي تغيّرت."""
    Line = apps.get_model("purchases", "PurchaseReturnLine")
    rows = list(
        Line.objects.filter(purchase_return__status="posted")
        .select_related("purchase_return", "purchase_line")
        .order_by("purchase_return__sequence", "purchase_return__created_at", "id")
    )
    by_purchase: dict = {}
    for rl in rows:
        by_purchase.setdefault(rl.purchase_line.purchase_id, []).append(rl)
    changed = 0
    for prows in by_purchase.values():
        changed += _rebalance_purchase(prows)
    return changed


def _rebalance_purchase(prows: list) -> int:
    returns: dict = {}  # معرّف المرتجع → (المرتجع، {معرّف البند: [سطوره]}) بترتيب التسلسل
    for rl in prows:
        ret, groups = returns.setdefault(rl.purchase_return_id, (rl.purchase_return, {}))
        groups.setdefault(rl.purchase_line_id, []).append(rl)
    lines: dict = {}  # معرّف البند → بند الشراء
    returned: dict = {}  # معرّف البند → المردود بالأساسية حتى الآن
    want: dict = {}  # (معرّف المرتجع، معرّف البند) → الحصة بالصيغة الحالية
    last_row: dict = {}  # معرّف البند → آخر سطر حامل له
    money = 0
    for ret, groups in returns.values():
        money += ret.total or 0
        for pl_id, rls in groups.items():
            pl = rls[0].purchase_line
            lines[pl_id] = pl
            full = pl.qty_milli * pl.unit_factor_milli // MILLI
            total = _line_total(pl)
            before = returned.get(pl_id, 0)
            after = before + sum(_base(rl) for rl in rls)
            want[(ret.pk, pl_id)] = _cum(total, min(after, full), full) - _cum(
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
        full = pl.qty_milli * pl.unit_factor_milli // MILLI
        total = _line_total(pl)
        if returned[pl_id] < full:
            capacity = total - ideal[pl_id] if residual > 0 else ideal[pl_id]
            open_lines.append((pl_id, max(capacity, 0), total))
        else:
            exhausted.append((pl_id, 0, total))
    alloc = _allocate(residual, open_lines, exhausted) if residual else {}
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
        ("purchases", "0005_purchase_return_line_amount_reconcile"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
