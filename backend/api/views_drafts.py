"""الموردون والمسودات (شراء، مرتجع شراء، جرد، تسوية). المسودة لا تمس المخزون ولا الأرصدة.

الاعتماد يأتي بعد نقطة 3أ عبر أوامر `services/posting.py`؛ لا زر اعتماد قبل ذلك.
"""

import datetime as dt
import unicodedata

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.catalog.models import Product, ProductUnit
from backend.core.models import DocumentStatus, Sequence
from backend.core.money import MoneyError, check_amount, check_milli, line_total
from backend.core.textnorm import normalize, normalized
from backend.inventory.models import (
    Adjustment,
    AdjustmentReason,
    InventoryCount,
    InventoryCountLine,
    StockBalance,
)
from backend.parties.models import Supplier
from backend.purchases.models import Purchase, PurchaseLine, PurchaseReturn, PurchaseReturnLine
from backend.services import posting
from backend.services.exceptions import InvalidDocument

from . import permissions as P
from .audit import record


def _visible_text(value) -> str:
    """النص بلا ما لا يُرى في طرفيه، أو "" إن لم يكن نصاً أو لم يبقَ فيه حرف مرئي."""
    if not isinstance(value, str):
        return ""

    def invisible(ch: str) -> bool:
        return ch.isspace() or unicodedata.category(ch) in ("Cf", "Cc", "Zs", "Zl", "Zp")

    start, end = 0, len(value)
    while start < end and invisible(value[start]):
        start += 1
    while end > start and invisible(value[end - 1]):
        end -= 1
    return value[start:end]


def _invalid(msg: str, status: int = 422):
    return Response({"error": "invalid", "detail": msg}, status=status)


# ---------- الموردون ----------


def supplier_json(s: Supplier) -> dict:
    return {
        "id": str(s.id),
        "name": s.name,
        "phone": s.phone,
        "note": s.note,
        "is_archived": s.is_archived,
        "payable": s.payable_balance,
    }


class SuppliersView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request):
        qs = Supplier.objects.filter(is_archived=False).order_by("name")
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.alias(name_norm=normalized("name")).filter(name_norm__icontains=normalize(q))
        return Response([supplier_json(s) for s in qs])

    def post(self, request):
        name = str(request.data.get("name", "")).strip()
        if not name:
            return _invalid("اسم المورد مطلوب")
        s = Supplier.objects.create(
            name=name[:120],
            phone=str(request.data.get("phone", ""))[:40],
            note=str(request.data.get("note", ""))[:300],
        )
        record(request.user, "supplier.create", "supplier", s.id, {"name": name})
        return Response(supplier_json(s), status=201)


class SupplierDetailView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request, pk):
        s = Supplier.objects.get(pk=pk)
        purchases = Purchase.objects.filter(supplier=s).order_by("-created_at")[:50]
        return Response(
            {**supplier_json(s), "purchases": [purchase_json(p, lines=False) for p in purchases]}
        )

    def patch(self, request, pk):
        s = Supplier.objects.get(pk=pk)
        wanted = {}
        for f, n in (("name", 120), ("phone", 40), ("note", 300)):
            if f in request.data:
                wanted[f] = str(request.data[f]).strip()[:n]
        if "name" in wanted and not _visible_text(wanted["name"]):
            return _invalid("اسم المورد مطلوب")
        if "is_archived" in request.data:
            if not isinstance(request.data["is_archived"], bool):
                return _invalid("is_archived قيمة منطقية")
            wanted["is_archived"] = request.data["is_archived"]
        changes = {f: v for f, v in wanted.items() if getattr(s, f) != v}
        if changes:
            before = {f"{f}_before": getattr(s, f) for f in changes}
            for f, v in changes.items():
                setattr(s, f, v)
            with transaction.atomic():
                # الحقول المتغيرة وحدها: الرصيد المستحق مشتق ولا يُكتب من نسخة قديمة
                s.save(update_fields=list(changes))
                record(request.user, "supplier.update", "supplier", s.id, {**changes, **before})
        return Response(supplier_json(s))


# ---------- الشراء ----------


def purchase_json(p: Purchase, lines: bool = True) -> dict:
    data = {
        "id": str(p.id),
        "number": p.number,
        "status": p.status,
        "supplier": supplier_json(p.supplier),
        "supplier_ref": p.supplier_ref,
        "invoice_date": p.invoice_date.isoformat(),
        "note": p.note,
        "total": p.total,
        "created_by": p.created_by.display_name,
        "created_at": p.created_at.isoformat(),
        "posted_at": p.posted_at.isoformat() if p.posted_at else None,
    }
    if lines:
        data["lines"] = [
            {
                "id": str(ln.id),
                "line_no": ln.line_no,
                "product_id": str(ln.product_id),
                "product": ln.product.name_ar,
                "product_unit_id": str(ln.product_unit_id) if ln.product_unit_id else None,
                "unit": ln.product_unit.unit.name_ar
                if ln.product_unit
                else ln.product.base_unit.name_ar,
                "qty_milli": ln.qty_milli,
                "unit_cost": ln.unit_cost,
                "total": ln.total,
                # للمرتجع بالوحدة الأساسية (عبوة من كرتونة، 3-U2): الإجمالي والمردود بالأساسية
                "unit_factor_milli": ln.unit_factor_milli,
                "base_qty_milli": posting.purchase_line_base_qty(ln),
                "returned_base_milli": posting.purchase_returned(ln)[0]
                if p.status == DocumentStatus.POSTED
                else 0,
            }
            for ln in p.lines.select_related("product__base_unit", "product_unit__unit")
        ]
    return data


def _write_purchase_lines(purchase: Purchase, lines) -> int | Response:
    if not isinstance(lines, list) or not lines:
        return _invalid("أضف بنداً واحداً على الأقل")
    if not all(isinstance(ln, dict) for ln in lines):  # بند ليس كائناً → 422 لا 500 (3-U5)
        return _invalid("بنود الفاتورة قائمة من بنود")
    purchase.lines.all().delete()
    total = 0
    for i, ln in enumerate(lines, 1):
        try:
            product = Product.objects.get(pk=ln.get("product_id"))
            unit = None
            factor = 1000
            if ln.get("product_unit_id"):
                unit = ProductUnit.objects.get(pk=ln["product_unit_id"], product=product)
                factor = unit.factor_milli
            qty = check_milli(ln.get("qty_milli"), name="الكمية")
            cost = check_amount(ln.get("unit_cost"), name="تكلفة الوحدة")
        except (Product.DoesNotExist, ProductUnit.DoesNotExist):
            return _invalid(f"البند {i}: صنف أو وحدة غير موجودة")
        except MoneyError as exc:
            return _invalid(f"البند {i}: {exc}")
        if qty == 0:
            return _invalid(f"البند {i}: الكمية صفر")
        if not product.is_weighed and qty % 1000:
            return _invalid(f"البند {i}: الصنف غير الموزون يقبل أعداداً صحيحة")
        line_sum = line_total(qty, cost)
        PurchaseLine.objects.create(
            purchase=purchase,
            line_no=i,
            product=product,
            product_unit=unit,
            qty_milli=qty,
            unit_factor_milli=factor,
            unit_cost=cost,
            total=line_sum,
        )
        total += line_sum
    return total


class PurchasesView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request):
        qs = Purchase.objects.select_related("supplier", "created_by")
        status = request.query_params.get("status")
        if status:
            qs = qs.filter(status=status)
        return Response([purchase_json(p, lines=False) for p in qs[:100]])

    def post(self, request):
        try:
            supplier = Supplier.objects.get(pk=request.data.get("supplier_id"), is_archived=False)
        except Supplier.DoesNotExist:
            return _invalid("اختر المورد")
        try:
            date = dt.date.fromisoformat(
                str(request.data.get("invoice_date") or timezone.localdate())
            )
        except ValueError:
            return _invalid("تاريخ غير صالح")
        with transaction.atomic():
            p = Purchase.objects.create(
                supplier=supplier,
                supplier_ref=str(request.data.get("supplier_ref", ""))[:60],
                invoice_date=date,
                note=str(request.data.get("note", ""))[:300],
                created_by=request.user,
            )
            total = _write_purchase_lines(p, request.data.get("lines"))
            if isinstance(total, Response):
                transaction.set_rollback(True)
                return total
            p.total = total
            p.save(update_fields=["total"])
        record(request.user, "purchase.draft.create", "purchase", p.id, {"total": total})
        return Response(purchase_json(p), status=201)


class PurchaseDetailView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request, pk):
        return Response(
            purchase_json(Purchase.objects.select_related("supplier", "created_by").get(pk=pk))
        )

    def put(self, request, pk):
        p = Purchase.objects.get(pk=pk)
        if p.status != DocumentStatus.DRAFT:
            return _invalid("المستند المعتمد لا يُعدَّل؛ التصحيح بمرتجع أو مستند عكسي", 409)
        with transaction.atomic():
            if "supplier_ref" in request.data:
                p.supplier_ref = str(request.data["supplier_ref"])[:60]
            if "note" in request.data:
                p.note = str(request.data["note"])[:300]
            if "invoice_date" in request.data:
                try:
                    p.invoice_date = dt.date.fromisoformat(str(request.data["invoice_date"]))
                except ValueError:
                    return _invalid("تاريخ غير صالح")
            if "lines" in request.data:
                total = _write_purchase_lines(p, request.data["lines"])
                if isinstance(total, Response):
                    transaction.set_rollback(True)
                    return total
                p.total = total
            p.save()
        record(request.user, "purchase.draft.update", "purchase", p.id, {"total": p.total})
        return self.get(request, pk)

    def delete(self, request, pk):
        p = Purchase.objects.get(pk=pk)
        if p.status != DocumentStatus.DRAFT:
            return _invalid("المستند المعتمد لا يُحذف", 409)
        p.delete()
        record(request.user, "purchase.draft.delete", "purchase", pk, {})
        return Response({"ok": True})


def draft_return_total(r: PurchaseReturn) -> int:
    """قيمة مسودة مرتجع الشراء كما سيحسبها الاعتماد الآن: البند المكرر يُجمع ويُسعَّر مرة، والسابق
    هو المعتمد حتى هذه اللحظة (3-U4)، والكميات بالوحدة الأساسية (3-U2). الاعتماد يعيد الحساب
    ويُلزم بقيمته؛ هذا للعرض فقط. مسودة سيرفضها الاعتماد (تجاوز المتبقي) تُعرض بصفر."""
    try:
        plan = posting.plan_purchase_return(r.lines.select_related("purchase_line__product"))
    except InvalidDocument:
        return 0
    return sum(amount for *_rest, amount in plan.values())


class PurchaseReturnsView(APIView):
    """مسودة مرتجع شراء من فاتورة معتمدة.

    الكمية لا تتجاوز المستلم؛ «ناقص ما رُدّ سابقاً» يُفرض نهائياً عند الاعتماد (3أ).
    """

    permission_classes = [P.perm("purchase.manage")]

    def post(self, request):
        if not isinstance(request.data, dict):  # جسم قائمة أو نص → 400 لا 500 (3-T4)
            return Response({"error": "invalid", "detail": "طلب المرتجع كائن"}, status=400)
        purchase = Purchase.objects.get(pk=request.data.get("purchase_id"))
        if purchase.status != DocumentStatus.POSTED:
            return _invalid("المرتجع من فاتورة شراء معتمدة فقط")
        # نص غير فارغ فقط: `null` كان يصير النص «None» فيجتاز الإلزام (3-W4)، وحروف لا تُرى (عرض
        # صفري، علامات اتجاه) تُعدّ فراغاً (3-X4)
        reason = _visible_text(request.data.get("reason"))
        if not reason:
            return _invalid("سبب المرتجع إلزامي")
        lines = request.data.get("lines") or []
        if not isinstance(lines, list) or not all(isinstance(ln, dict) for ln in lines):
            return Response(
                {"error": "invalid", "detail": "بنود المرتجع قائمة من بنود"}, status=400
            )
        with transaction.atomic():
            r = PurchaseReturn.objects.create(
                purchase=purchase, reason=reason[:200], created_by=request.user
            )
            total = 0
            for ln in lines:
                pl = PurchaseLine.objects.get(pk=ln.get("purchase_line_id"), purchase=purchase)
                # الكمية بوحدة الشراء أو بالوحدة الأساسية (عبوة من كرتونة، 3-U2)؛ أحدهما لا كلاهما
                has_pu = ln.get("qty_milli") is not None
                has_base = ln.get("base_qty_milli") is not None
                if has_pu == has_base:
                    transaction.set_rollback(True)
                    return _invalid("حدد كمية المرتجع بوحدة الشراء أو بالوحدة الأساسية", 400)
                try:
                    if has_base:
                        base = check_milli(ln.get("base_qty_milli"), name="الكمية")
                        qty = base * 1000 // pl.unit_factor_milli  # للعرض بوحدة الشراء
                    else:
                        base, qty = None, check_milli(ln.get("qty_milli"), name="الكمية")
                except MoneyError as exc:
                    transaction.set_rollback(True)
                    return _invalid(str(exc))
                PurchaseReturnLine.objects.create(
                    purchase_return=r, purchase_line=pl, qty_milli=qty, base_qty_milli=base
                )
            if not lines:
                transaction.set_rollback(True)
                return _invalid("أضف بنداً")
            try:  # الفحوص نفسها التي سيجريها الاعتماد: المتبقي، العبوة الكاملة، الصفر
                posting.plan_purchase_return(r.lines.select_related("purchase_line__product"))
            except InvalidDocument as exc:
                transaction.set_rollback(True)
                return _invalid(str(exc), 400)
            total = draft_return_total(r)
            r.total = total
            r.save(update_fields=["total"])
        record(
            request.user, "purchase_return.draft.create", "purchase_return", r.id, {"total": total}
        )
        return Response({"id": str(r.id), "status": r.status, "total": total}, status=201)


# ---------- الجرد والتسويات ----------


def count_json(c: InventoryCount) -> dict:
    lines = []
    for ln in c.lines.select_related("product__base_unit"):
        diff = None if ln.counted_qty_milli is None else ln.counted_qty_milli - ln.system_qty_milli
        lines.append(
            {
                "id": str(ln.id),
                "product_id": str(ln.product_id),
                "product": ln.product.name_ar,
                "unit": ln.product.base_unit.name_ar,
                "system_qty_milli": ln.system_qty_milli,
                "counted_qty_milli": ln.counted_qty_milli,
                "diff_milli": diff,
                "reason": ln.reason,
                "note": ln.note,
            }
        )
    return {
        "id": str(c.id),
        "number": c.number,
        "status": c.status,
        "reference_at": c.reference_at.isoformat(),
        "note": c.note,
        "created_by": c.created_by.display_name,
        "lines": lines,
        "counted": sum(1 for x in lines if x["counted_qty_milli"] is not None),
    }


class CountsView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def get(self, request):
        return Response(
            [
                {**count_json(c), "lines": None}
                for c in InventoryCount.objects.select_related("created_by")[:50]
            ]
        )

    def post(self, request):
        """جلسة جرد لأصناف محددة أو فئة أو الكل؛ لقطة المسجَّل لحظة البدء."""
        if InventoryCount.objects.filter(status="draft").exists():
            return _invalid("توجد جلسة جرد مفتوحة؛ أكملها أو ألغها أولاً", 409)
        qs = Product.objects.filter(is_active=True)
        if request.data.get("category_id"):
            qs = qs.filter(category_id=request.data["category_id"])
        if request.data.get("product_ids"):
            qs = qs.filter(id__in=request.data["product_ids"])
        products = list(qs)
        if not products:
            return _invalid("لا أصناف في النطاق المحدد")
        with transaction.atomic():
            seq = Sequence.objects.filter(scope="global").aggregate(m=Max("last"))["m"] or 0
            c = InventoryCount.objects.create(
                reference_at=timezone.now(),
                reference_sequence=seq,
                note=str(request.data.get("note", ""))[:300],
                created_by=request.user,
            )
            balances = dict(
                StockBalance.objects.filter(product__in=products).values_list(
                    "product_id", "qty_milli"
                )
            )
            InventoryCountLine.objects.bulk_create(
                [
                    InventoryCountLine(count=c, product=p, system_qty_milli=balances.get(p.id, 0))
                    for p in products
                ]
            )
        record(
            request.user,
            "inventory.count.start",
            "inventory_count",
            c.id,
            {"products": len(products)},
        )
        return Response(count_json(c), status=201)


class CountDetailView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def get(self, request, pk):
        return Response(count_json(InventoryCount.objects.get(pk=pk)))

    def put(self, request, pk):
        """إدخال المعدود لبنود (لا يملأ النظام هذا الحقل أبداً)."""
        c = InventoryCount.objects.get(pk=pk)
        if c.status != "draft":
            return _invalid("الجلسة ليست مفتوحة", 409)
        reasons = set(AdjustmentReason.values)
        items = request.data.get("lines") or []
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            return _invalid("بنود الجرد قائمة من بنود")  # 3-U5
        with transaction.atomic():
            for item in items:
                ln = InventoryCountLine.objects.get(pk=item.get("id"), count=c)
                value = item.get("counted_qty_milli")
                if value is not None:
                    try:
                        check_milli(value, name="المعدود")
                    except MoneyError as exc:
                        transaction.set_rollback(True)
                        return _invalid(str(exc))
                    if not ln.product.is_weighed and value % 1000:
                        transaction.set_rollback(True)
                        return _invalid(f"{ln.product.name_ar}: عدد صحيح فقط")
                ln.counted_qty_milli = value
                if isinstance(item.get("reason"), str) and item["reason"] in reasons:
                    ln.reason = item["reason"]
                if "note" in item:
                    ln.note = str(item["note"])[:200]
                ln.save()
        return self.get(request, pk)

    def delete(self, request, pk):
        c = InventoryCount.objects.get(pk=pk)
        if c.status != "draft":
            return _invalid("الجلسة المعتمدة لا تُلغى", 409)
        c.status = "cancelled"
        c.save(update_fields=["status"])
        record(request.user, "inventory.count.cancel", "inventory_count", c.id, {})
        return Response({"ok": True})


def adjustment_json(a: Adjustment) -> dict:
    return {
        "id": str(a.id),
        "number": a.number,
        "status": a.status,
        "product_id": str(a.product_id),
        "product": a.product.name_ar,
        "qty_milli": a.qty_milli,
        "reason": a.reason,
        "note": a.note,
        "created_by": a.created_by.display_name,
        "created_at": a.created_at.isoformat(),
    }


class AdjustmentsView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def get(self, request):
        return Response(
            [
                adjustment_json(a)
                for a in Adjustment.objects.select_related("product", "created_by")[:100]
            ]
        )

    def post(self, request):
        reason = request.data.get("reason")
        if reason not in AdjustmentReason.values or reason == AdjustmentReason.COUNT:
            return _invalid("اختر سبباً: تالف أو منتهي أو فقد أو أخرى")
        qty = request.data.get("qty_milli")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty == 0:
            return _invalid("الكمية عدد صحيح بوحدة الألف (سالب للنقص)")
        product = Product.objects.get(pk=request.data.get("product_id"))
        if not product.is_weighed and qty % 1000:
            return _invalid("الصنف غير الموزون يقبل أعداداً صحيحة")
        note = _visible_text(request.data.get("note"))  # لا «None» ولا حروف لا تُرى (3-Y4)
        if reason == AdjustmentReason.OTHER and not note:
            return _invalid("اكتب السبب في الملاحظة")
        a = Adjustment.objects.create(
            product=product, qty_milli=qty, reason=reason, note=note[:200], created_by=request.user
        )
        record(
            request.user,
            "inventory.adjustment.draft",
            "adjustment",
            a.id,
            {"qty_milli": qty, "reason": reason},
        )
        return Response(adjustment_json(a), status=201)


class AdjustmentDetailView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def delete(self, request, pk):
        a = Adjustment.objects.get(pk=pk)
        if a.status != "draft":
            return _invalid("التسوية المعتمدة لا تُحذف؛ تُعكس", 409)
        a.delete()
        record(request.user, "inventory.adjustment.delete", "adjustment", pk, {})
        return Response({"ok": True})
