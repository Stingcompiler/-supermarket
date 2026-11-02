"""إعادة التسعير الجمعي وعكسه (ملف محمي — Fable فقط).

- النطاق: فئة، أو مجموعة أصناف، أو الكل (النشطة).
- القاعدة: نسبة (`value` بالألف: 100 = +10%، −50 = −5%) أو مبلغ ثابت بالجنيه للوحدة الأساسية
  (لوحدات البيع يُضرب في معاملها).
- التقريب الاختياري لأقرب 10/50/100 جنيه (ROUND_HALF_UP). السعر الناتج لا يقل عن 1.
- التنفيذ ينشئ `BulkRepriceJob` و`PriceHistory` لكل تغيير؛ العكس يعيد كل سعر إلى ما قبل
  العملية من سجلها ويكتب `PriceHistory(bulk_reversal)`، ويرفض إن سبق عكسها.
كل شيء داخل معاملة واحدة.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from .models import BulkRepriceJob, PriceHistory, PriceSource, Product, ProductUnit

MODES = ("percent", "amount")
ROUNDINGS = (0, 10, 50, 100)


class RepriceError(ValueError):
    pass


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


def apply(
    actor, scope: dict, mode: str, value: int, rounding: int = 0, note: str = ""
) -> BulkRepriceJob:
    with transaction.atomic():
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
            )
            if c.unit_id is None:
                Product.objects.filter(pk=c.product_id).update(sale_price=c.new_price)
            else:
                ProductUnit.objects.filter(pk=c.unit_id).update(sale_price=c.new_price)
        return job


def reverse(actor, job: BulkRepriceJob, reason: str = "") -> int:
    """يعيد كل سعر غيّرته العملية إلى قيمته قبلها. يعيد عدد الأسعار المستعادة."""
    with transaction.atomic():
        job.refresh_from_db()
        if job.status != "applied":
            raise RepriceError("هذه العملية معكوسة بالفعل")
        restored = 0
        history = PriceHistory.objects.filter(bulk_job_id=job.id, source=PriceSource.BULK)
        for h in history:
            if h.product_unit_id is None:
                current = Product.objects.values_list("sale_price", flat=True).get(pk=h.product_id)
                Product.objects.filter(pk=h.product_id).update(sale_price=h.old_price)
            else:
                current = ProductUnit.objects.values_list("sale_price", flat=True).get(
                    pk=h.product_unit_id
                )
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
            )
            restored += 1
        job.status = "reversed"
        job.reversed_by = actor
        job.reversed_at = timezone.now()
        job.save(update_fields=["status", "reversed_by", "reversed_at"])
        return restored
