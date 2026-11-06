# N-031 (3-Y1/3-Y3): ترحيل جديد (0004 لا يُعدَّل في مكانه) يعيد حساب ما قُيِّد لكل بند بحسب حقبته ثم
# يطابقه مع ما حُسب بعد 0003 من التوزيع القديم، ويسجّل تسلسل تطبيقه.
#
# - «الحقبة الحالية» (بعد 0003) تُعرف بتاريخ الاعتماد، وأيضاً بالتسلسل: مرتجع تسلسله أكبر من أول مرتجع
#   بعد 0003 حديثٌ ولو رجعت ساعة الجهاز (3-Y3). ولا يُمس ما كتبه الاعتماد.
# - المرتجعات بعد 0003 حُسبت من التوزيع الذي كان في القاعدة آنذاك؛ إعادة توزيع ما قبلها (0004) تجعل
#   بنداً استُنفد بعد 0003 يحمل قيمة لا تطابق ما قُيِّد له فيختلف المستحق (3-Y1). الحقيقة المسجَّلة هي
#   قيمة أول مرتجع بعد 0003 لكل بند: ما قُيِّد له قبله = التراكمي عند ذاك المرتجع ناقص قيمته، فيُضبط
#   مجموع حصصه قبل 0003 عليها، والفرق يُنقل داخل المرتجع نفسه إلى بند مفتوح (قيمة المرتجع المقيَّدة
#   لا تتغير). ما قُيِّد فعلاً لا يُلمس؛ التصحيح في التوزيع وحده.
# - يسجّل آخر تسلسل عند تطبيقه في `core_sequence` (`purchases.0005`) ليُعتمد في أي تصحيح لاحق التسلسل
#   لا الساعة.

import importlib
import logging

from django.db import migrations

log = logging.getLogger(__name__)
M4 = "backend.purchases.migrations.0004_purchase_return_line_amount_by_era"


def _m4():
    return importlib.import_module(M4)


def _base(rl) -> int:
    pl = rl.purchase_line
    return (
        rl.base_qty_milli
        if rl.base_qty_milli is not None
        else rl.qty_milli * pl.unit_factor_milli // 1000
    )


def current_return_ids(apps, t3) -> set:
    """المرتجعات المعتمدة بالشيفرة الحالية: بتاريخ اعتمادها بعد تطبيق 0003، أو بتسلسل أكبر من أول
    مرتجع كذلك (ساعة رجعت إلى ما قبل 0003، 3-Y3)."""
    Return = apps.get_model("purchases", "PurchaseReturn")
    if t3 is None:
        return set()
    posted = list(Return.objects.filter(status="posted").only("id", "posted_at", "created_at", "sequence"))
    after = [r for r in posted if (r.posted_at or r.created_at) >= t3]
    if not after:
        return set()
    min_seq = min((r.sequence for r in after if r.sequence is not None), default=None)
    ids = {r.pk for r in after}
    if min_seq is not None:
        ids |= {r.pk for r in posted if r.sequence is not None and r.sequence > min_seq}
    return ids


def recompute_amounts(apps, t2, current_ids: set) -> int:
    """كـ`0004.recompute_amounts` لكن «الحالي» بالمجموعة المعطاة لا بالتاريخ وحده."""
    m4 = _m4()
    Return = apps.get_model("purchases", "PurchaseReturn")
    returned_pu: dict = {}
    returned_base: dict = {}
    changed = 0
    for ret in Return.objects.filter(status="posted").order_by("sequence", "created_at"):
        groups: dict = {}
        for rl in ret.lines.select_related("purchase_line").order_by("id"):
            pl = rl.purchase_line
            g = groups.setdefault(rl.purchase_line_id, [pl, [], 0, 0, 0])
            g[1].append(rl)
            g[2] += rl.qty_milli
            g[3] += _base(rl)
            g[4] += m4._row(rl.qty_milli, pl.unit_cost) if pl.total else 0
        est_pu, est_base, est_row = [], [], []
        for pl, _lines, wanted_pu, wanted_base, row_sum in groups.values():
            total = pl.total or 0
            full_base = pl.qty_milli * pl.unit_factor_milli // 1000
            a_pu, a_base = returned_pu.get(pl.id, 0), returned_base.get(pl.id, 0)
            est_pu.append(
                m4._cum(total, a_pu + wanted_pu, pl.qty_milli) - m4._cum(total, a_pu, pl.qty_milli)
                if pl.qty_milli
                else 0
            )
            est_base.append(
                (
                    m4._cum(total, a_base + wanted_base, full_base)
                    - m4._cum(total, a_base, full_base)
                )
                if full_base
                else 0
            )
            est_row.append(row_sum)
            returned_pu[pl.id] = a_pu + wanted_pu
            returned_base[pl.id] = a_base + wanted_base
        if ret.pk in current_ids:
            continue  # قيمته كتبها الاعتماد (D-144 فما بعد)
        posted_at = ret.posted_at or ret.created_at
        if t2 is not None and posted_at >= t2:
            amounts = list(est_base)
        elif sum(est_pu) == ret.total:
            amounts = list(est_pu)
        elif sum(est_row) == ret.total:
            amounts = list(est_row)
        else:
            amounts = list(est_pu)
        if amounts and sum(amounts) != ret.total:
            biggest = max(range(len(amounts)), key=lambda k: amounts[k])
            amounts[biggest] += ret.total - sum(amounts)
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


def _holder(rows):
    """سطر البند الذي يحمل قيمته في المرتجع (الأول، وعليه القيمة)."""
    return max(rows, key=lambda rl: (rl.amount, -int(str(rl.id).replace("-", ""), 16) % 10**9))


def reconcile_post_t3(apps, current_ids: set) -> int:
    """لكل بند شراء له مرتجع بالشيفرة الحالية: ما قُيِّد له قبل ذاك المرتجع = التراكمي عنده ناقص قيمته
    (حقيقة مسجَّلة)؛ تُضبط حصصه قبل 0003 عليها، والفرق يُنقل داخل المرتجع نفسه إلى بند آخر (مفتوح إن
    وُجد) فلا تتغير قيمة أي مرتجع مقيَّدة (3-Y1). يعيد عدد البنود التي ضُبطت."""
    m4 = _m4()
    Line = apps.get_model("purchases", "PurchaseReturnLine")
    if not current_ids:
        return 0
    rows = list(
        Line.objects.filter(purchase_return__status="posted")
        .select_related("purchase_return", "purchase_line")
        .order_by("purchase_return__sequence", "id")
    )
    by_line: dict = {}
    for rl in rows:
        by_line.setdefault(rl.purchase_line_id, []).append(rl)
    lines_with_current = {
        pl_id for pl_id, rls in by_line.items() if any(rl.purchase_return_id in current_ids for rl in rls)
    }
    fixed = 0
    for pl_id in lines_with_current:
        rls = by_line[pl_id]
        pre = [rl for rl in rls if rl.purchase_return_id not in current_ids]
        post = [rl for rl in rls if rl.purchase_return_id in current_ids]
        if not pre or not post:
            continue
        pl = rls[0].purchase_line
        first_seq = min(rl.purchase_return.sequence for rl in post)
        first_rows = [rl for rl in post if rl.purchase_return.sequence == first_seq]
        base_through = sum(_base(rl) for rl in rls if rl.purchase_return.sequence <= first_seq)
        full = pl.qty_milli * pl.unit_factor_milli // 1000
        if not full:
            continue
        target_before = m4._cum(pl.total or 0, base_through, full) - sum(rl.amount for rl in first_rows)
        delta = target_before - sum(rl.amount for rl in pre)
        if delta == 0:
            continue
        last_pre = _holder([rl for rl in pre if rl.purchase_return_id == pre[-1].purchase_return_id])
        ret = last_pre.purchase_return
        others = [
            rl
            for rl in rows
            if rl.purchase_return_id == ret.pk and rl.purchase_line_id != pl_id
        ]
        if not others:
            log.warning("purchase return %s: single-line return cannot absorb %s", ret.pk, delta)
            continue
        open_rows = [rl for rl in others if rl.purchase_line_id not in lines_with_current]
        pool = open_rows or others
        groups: dict = {}
        for rl in pool:
            groups.setdefault(rl.purchase_line_id, []).append(rl)
        counterpart = _holder(max(groups.values(), key=lambda g: sum(r.amount for r in g)))
        last_pre.amount += delta
        counterpart.amount -= delta
        last_pre.save(update_fields=["amount"])
        counterpart.save(update_fields=["amount"])
        fixed += 1
    return fixed


def record_apply_sequence(apps) -> None:
    """آخر تسلسل عند تطبيق هذا الترحيل: أي تصحيح لاحق يفصل الحِقب به لا بالساعة (3-Y3)."""
    Sequence = apps.get_model("core", "Sequence")
    last = Sequence.objects.filter(scope="global").values_list("last", flat=True).first() or 0
    Sequence.objects.update_or_create(scope="purchases.0005", defaults={"last": last})


def forwards(apps, schema_editor):
    m4 = _m4()
    t2 = m4.applied_at("0002_purchase_return_base_qty")
    t3 = m4.applied_at("0003_purchase_return_line_amount")
    current = current_return_ids(apps, t3)
    recompute_amounts(apps, t2, current)
    reconcile_post_t3(apps, current)
    record_apply_sequence(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
        ("purchases", "0004_purchase_return_line_amount_by_era"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
