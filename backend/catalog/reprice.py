"""إعادة التسعير الجمعي وعكسه (ملف محمي — Fable فقط).

- النطاق: فئة، أو مجموعة أصناف، أو الكل (النشطة).
- القاعدة: نسبة (`value` بالألف: 100 = +10%، −50 = −5%) أو مبلغ ثابت بالجنيه للوحدة الأساسية
  (لوحدات البيع يُضرب في معاملها).
- التقريب الاختياري لأقرب 10/50/100 جنيه (ROUND_HALF_UP). السعر الناتج لا يقل عن 1.
- التنفيذ كتابة تجارية بمفتاح تكرار (`run_idempotent`): نفس المفتاح لا يضاعف الزيادة. ينشئ
  `BulkRepriceJob` و`PriceHistory` لكل تغيير.
- العكس يعيد كل سعر إلى ما قبل العملية من سجلها ويكتب `PriceHistory(bulk_reversal)`، ويرفض إن
  سبق عكسها. عملية جمعية لاحقة سارية على نفس الأسعار تمنع العكس حتى تُعكس هي أولاً (ترتيب
  معاكس للتنفيذ)؛ التعديل الفردي اللاحق يُستبدل ويُسجَّل.
كل شيء داخل معاملة واحدة.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from backend.services._tx import next_sequence, run_idempotent

from .models import BulkRepriceJob, PriceHistory, PriceSource, Product, ProductUnit

MODES = ("percent", "amount")
ROUNDINGS = (0, 10, 50, 100)


class RepriceError(ValueError):
    pass


class PricesChangedSince(RepriceError):
    """عملية جمعية لاحقة سارية غيّرت أسعاراً من هذه؛ `changed`: [{product, unit, job_id, …}]."""

    def __init__(self, changed: list[dict]):
        names = "، ".join(dict.fromkeys(c["product"] for c in changed))
        super().__init__(f"عملية لاحقة غيّرت أسعاراً من هذه؛ اعكس اللاحقة أولاً: {names}")
        self.changed = changed


@dataclass(frozen=True)
class Change:
    product_id: str
    product_name: str
    unit_id: str | None  # None = الوحدة الأساسية
    unit_name: str
    old_price: int
    new_price: int


def _round_to(value: Decimal, step: int) -> int:
    if step == 0:
        return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return int((value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * step


def compute_price(old: int, mode: str, value: int, rounding: int, factor_milli: int = 1000) -> int:
    if mode == "percent":
        new = Decimal(old) * (Decimal(1000) + Decimal(value)) / Decimal(1000)
    elif mode == "amount":
        new = Decimal(old) + Decimal(value) * Decimal(factor_milli) / Decimal(1000)
    else:
        raise RepriceError("القاعدة نسبة أو مبلغ")
    return max(1, _round_to(new, rounding))


def _scope_products(scope: dict):
    qs = Product.objects.filter(is_active=True).select_related("base_unit")
    if scope.get("category_id"):
        qs = qs.filter(category_id=scope["category_id"])
    elif scope.get("product_ids"):
        qs = qs.filter(id__in=scope["product_ids"])
    elif not scope.get("all"):
        raise RepriceError("حدد النطاق: فئة أو أصناف أو الكل")
    return qs.order_by("name_ar")


def _validate(mode: str, value: int, rounding: int) -> None:
    if mode not in MODES:
        raise RepriceError("القاعدة نسبة أو مبلغ")
    if isinstance(value, bool) or not isinstance(value, int) or value == 0:
        raise RepriceError("القيمة عدد صحيح غير صفري")
    if mode == "percent" and not -900 <= value <= 5000:
        raise RepriceError("النسبة بين −90% و+500%")
    if rounding not in ROUNDINGS:
        raise RepriceError("التقريب 0 أو 10 أو 50 أو 100")


def preview(scope: dict, mode: str, value: int, rounding: int = 0) -> list[Change]:
    _validate(mode, value, rounding)
    changes: list[Change] = []
    for p in _scope_products(scope).prefetch_related("units__unit"):
        new = compute_price(p.sale_price, mode, value, rounding)
        if new != p.sale_price:
            changes.append(
                Change(str(p.id), p.name_ar, None, p.base_unit.name_ar, p.sale_price, new)
            )
        for u in p.units.all():
            new_u = compute_price(u.sale_price, mode, value, rounding, u.factor_milli)
            if new_u != u.sale_price:
                changes.append(
                    Change(str(p.id), p.name_ar, str(u.id), u.unit.name_ar, u.sale_price, new_u)
                )
    return changes


def apply_with_key(
    actor,
    scope: dict,
    mode: str,
    value: int,
    rounding: int = 0,
    note: str = "",
    idempotency_key: str | None = None,
) -> tuple[BulkRepriceJob, bool]:
    """ينفّذ إعادة التسعير مرة واحدة لكل مفتاح. يعيد (العملية، هل أُعيدت من السجل)."""
    _validate(mode, value, rounding)
    payload = {"scope": scope, "mode": mode, "value": value, "rounding": rounding, "note": note}

    def do():
        changes = preview(scope, mode, value, rounding)
        if not changes:
            raise RepriceError("لا تغيير في الأسعار بهذه القاعدة")
        job = BulkRepriceJob.objects.create(
            scope=scope,
            mode=mode,
            value=value,
            rounding=rounding,
            changes=len(changes),
            note=note[:200],
            created_by=actor,
        )
        seq = next_sequence()  # تسلسل واحد للعملية كلها؛ الترتيب بين العمليات لا بالساعة
        for c in changes:
            PriceHistory.objects.create(
                product_id=c.product_id,
                product_unit_id=c.unit_id,
                old_price=c.old_price,
                new_price=c.new_price,
                source=PriceSource.BULK,
                reason=note[:200],
                bulk_job_id=job.id,
                changed_by=actor,
                sequence=seq,
            )
            if c.unit_id is None:
                Product.objects.filter(pk=c.product_id).update(sale_price=c.new_price)
            else:
                ProductUnit.objects.filter(pk=c.unit_id).update(sale_price=c.new_price)
        return job.id, {"changes": len(changes)}

    res = run_idempotent(idempotency_key or uuid.uuid4().hex, "reprice.apply", payload, do)
    return BulkRepriceJob.objects.get(pk=res.document_id), res.replayed


def apply(
    actor,
    scope: dict,
    mode: str,
    value: int,
    rounding: int = 0,
    note: str = "",
    idempotency_key: str | None = None,
) -> BulkRepriceJob:
    return apply_with_key(actor, scope, mode, value, rounding, note, idempotency_key)[0]


def _later_bulk_jobs(h: PriceHistory, job_id) -> list[dict]:
    """عمليات جمعية لاحقة ما زالت سارية غيّرت السعر نفسه بعد هذا السجل.

    «لاحقة» بالتسلسل العام؛ سجلات قديمة بلا تسلسل تُرتَّب بوقتها (قبل 0004 فقط).
    """
    qs = PriceHistory.objects.filter(
        product_id=h.product_id, product_unit_id=h.product_unit_id, source=PriceSource.BULK
    ).exclude(bulk_job_id=job_id)
    if h.sequence is not None:
        # كل سجل مسلسل لاحق لكل سجل بلا تسلسل؛ فلا يُعدّ القديم لاحقاً لهذا مهما كان وقته
        qs = qs.filter(sequence__gt=h.sequence)
    else:
        # سجل بلا تسلسل سابق للترحيل: كل سجل مسلسل لاحق له مهما قالت ساعة الجهاز
        qs = qs.filter(Q(sequence__isnull=False) | Q(changed_at__gt=h.changed_at))
    later = qs.values_list("bulk_job_id", flat=True)
    applied = BulkRepriceJob.objects.filter(pk__in=set(later), status="applied").order_by(
        "-created_at"
    )
    return [
        {
            "product": h.product.name_ar,
            "unit": h.product_unit.unit.name_ar if h.product_unit_id else "",
            "job_id": str(j.id),
            "job_note": j.note,
            "job_created_at": j.created_at.isoformat(),
        }
        for j in applied
    ]


def reverse_report(actor, job: BulkRepriceJob, reason: str = "") -> dict:
    """يعيد كل سعر غيّرته العملية إلى قيمته قبلها. يعيد {"restored", "changed"}.

    سعر غيّرته بعدها عملية جمعية أخرى ما زالت سارية لا يُكتب فوقه: يُرفض العكس كله
    (`PricesChangedSince` بقائمة العمليات اللاحقة) حتى تُعكس اللاحقة أولاً، فيبقى السجل متسقاً
    (عكس اللاحقة بعد عكس السابقة كان يعيد تطبيق السابقة). التعديل الفردي بعد العملية يُستبدل
    ويُسجَّل ما كان قائماً في سجل العكس.
    """
    with transaction.atomic():
        job.refresh_from_db()
        if job.status != "applied":
            raise RepriceError("هذه العملية معكوسة بالفعل")
        history = list(
            PriceHistory.objects.filter(bulk_job_id=job.id, source=PriceSource.BULK).select_related(
                "product", "product_unit__unit"
            )
        )
        changed = [c for h in history for c in _later_bulk_jobs(h, job.id)]
        if changed:
            raise PricesChangedSince(changed)
        restored = 0
        seq = next_sequence()
        for h in history:
            if h.product_unit_id is None:
                current = Product.objects.values_list("sale_price", flat=True).get(pk=h.product_id)
            else:
                current = ProductUnit.objects.values_list("sale_price", flat=True).get(
                    pk=h.product_unit_id
                )
            if h.product_unit_id is None:
                Product.objects.filter(pk=h.product_id).update(sale_price=h.old_price)
            else:
                ProductUnit.objects.filter(pk=h.product_unit_id).update(sale_price=h.old_price)
            PriceHistory.objects.create(
                product_id=h.product_id,
                product_unit_id=h.product_unit_id,
                old_price=current,
                new_price=h.old_price,
                source=PriceSource.BULK_REVERSAL,
                reason=reason[:200],
                bulk_job_id=job.id,
                changed_by=actor,
                sequence=seq,
            )
            restored += 1
        job.status = "reversed"
        job.reversed_by = actor
        job.reversed_at = timezone.now()
        job.save(update_fields=["status", "reversed_by", "reversed_at"])
        return {"restored": restored, "changed": changed}


def reverse(actor, job: BulkRepriceJob, reason: str = "") -> int:
    """يعيد عدد الأسعار المستعادة (انظر `reverse_report`)."""
    return reverse_report(actor, job, reason)["restored"]
