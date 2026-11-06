"""المرحلة 3.II: اعتماد المسودات عبر أوامر النواة، دفعات المورد وكشفه، إعادة التسعير الجمعي،
وإعدادات المتجر المالية. لا منطق مالي هنا: كل كتابة تجارية في services/posting.py أو reprice.py.
"""

import uuid

from django.db import transaction
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.alerts import engine as alerts
from backend.cash.models import Shift, ShiftStatus
from backend.catalog import reprice
from backend.catalog.models import BulkRepriceJob, Category
from backend.core.models import DocumentStatus, Store
from backend.inventory.models import Adjustment
from backend.ledger.models import PayableEntry
from backend.ledger.payables import outstanding
from backend.parties.models import Supplier
from backend.purchases.models import Purchase, PurchaseReturn, SupplierPayment
from backend.services import posting

from . import permissions as P
from .audit import record
from .common import IDEMPOTENCY_HEADER, idempotency_key
from .views_drafts import _visible_text, adjustment_json, count_json, purchase_json, supplier_json


def _open_shift_id():
    shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
    return shift.id if shift else None


class PurchasePostView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def post(self, request, pk):
        mark = alerts.stock_mark()
        res = posting.post_purchase(request.user, pk, idempotency_key(request))
        alerts.on_stock_moved_after(mark)
        p = Purchase.objects.select_related("supplier", "created_by").get(pk=pk)
        return Response(
            {"purchase": purchase_json(p), "result": res.result, "replayed": res.replayed}
        )


def return_json(r: PurchaseReturn) -> dict:
    from .views_drafts import draft_return_total

    # المسودة تُعرض بقيمتها كما سيعتمدها الاعتماد الآن، لا بما حُفظ عند إنشائها (3-U4)
    total = draft_return_total(r) if r.status == DocumentStatus.DRAFT else r.total
    return {
        "id": str(r.id),
        "number": r.number,
        "status": r.status,
        "reason": r.reason,
        "total": total,
        "purchase_id": str(r.purchase_id),
        "created_at": r.created_at.isoformat(),
        "lines": [
            {
                "purchase_line_id": str(rl.purchase_line_id),
                "product": rl.purchase_line.product.name_ar,
                "qty_milli": rl.qty_milli,
                # بالوحدة الأساسية (3-U2): المحفوظ، أو المشتق من وحدة الشراء للمسودة
                "base_qty_milli": rl.base_qty_milli
                if rl.base_qty_milli is not None
                else rl.qty_milli * rl.purchase_line.unit_factor_milli // 1000,
                "unit_factor_milli": rl.purchase_line.unit_factor_milli,
            }
            for rl in r.lines.select_related("purchase_line__product")
        ],
    }


class PurchaseReturnsListView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request, pk):
        return Response([return_json(r) for r in PurchaseReturn.objects.filter(purchase_id=pk)])


class PurchaseReturnPostView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def post(self, request, pk):
        mark = alerts.stock_mark()
        res = posting.post_purchase_return(request.user, pk, idempotency_key(request))
        alerts.on_stock_moved_after(mark)
        return Response(
            {
                "return": return_json(PurchaseReturn.objects.get(pk=pk)),
                "result": res.result,
                "replayed": res.replayed,
            }
        )


class PurchaseReturnDetailView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request, pk):
        return Response(return_json(PurchaseReturn.objects.get(pk=pk)))

    def delete(self, request, pk):
        r = PurchaseReturn.objects.get(pk=pk)
        if r.status != DocumentStatus.DRAFT:
            return Response({"error": "invalid", "detail": "المرتجع المعتمد لا يُحذف"}, status=409)
        r.delete()
        record(request.user, "purchase_return.draft.delete", "purchase_return", pk, {})
        return Response({"ok": True})


class SupplierStatementView(APIView):
    permission_classes = [P.perm("purchase.manage")]

    def get(self, request, pk):
        s = Supplier.objects.get(pk=pk)
        numbers = dict(Purchase.objects.filter(supplier=s).values_list("id", "number"))
        numbers.update(
            dict(PurchaseReturn.objects.filter(purchase__supplier=s).values_list("id", "number"))
        )
        rows = [
            {
                "sequence": e.sequence,
                "type": "entry",
                "kind": e.kind,
                "amount": e.amount,
                "ref": numbers.get(e.source_id, ""),
                "at": e.created_at.isoformat(),
                "due": e.due_date.isoformat(),
                "remaining": e.remaining,
            }
            for e in PayableEntry.objects.filter(supplier=s)
        ]
        for pay in SupplierPayment.objects.filter(supplier=s, status=DocumentStatus.POSTED):
            rows.append(
                {
                    "sequence": pay.sequence,
                    "type": "payment",
                    "kind": pay.method,
                    "amount": -pay.amount,
                    "ref": pay.number,
                    "at": pay.posted_at.isoformat(),
                    "reference": pay.reference,
                }
            )
        rows.sort(key=lambda r: r["sequence"])
        running = 0
        for r in rows:
            running += r["amount"]
            r["balance_after"] = running
        return Response(
            {"supplier": {**supplier_json(s), "payable": outstanding(s.id)}, "rows": rows}
        )


class SupplierPaymentsView(APIView):
    """دفعة لمورد: تُنشأ وتُعتمد في معاملة واحدة؛ فشل الاعتماد لا يترك مسودة يتيمة."""

    permission_classes = [P.perm("purchase.manage")]

    def post(self, request, pk):
        key = idempotency_key(request)
        amount = request.data.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            return Response({"error": "invalid", "detail": "المبلغ عدد صحيح موجب"}, status=422)
        method = request.data.get("method")
        if method not in ("cash", "bank"):
            return Response({"error": "invalid", "detail": "الوسيلة نقد أو تحويل"}, status=422)
        existing = SupplierPayment.objects.filter(idempotency_key=key).first()
        if existing is not None:  # إعادة الطلب نفسه: النتيجة الأصلية دون إنشاء مسودة ثانية
            res = posting.post_supplier_payment(
                request.user, existing.id, key, shift_id=_open_shift_id()
            )
            return Response({"result": res.result, "replayed": True})
        with transaction.atomic():
            payment = SupplierPayment.objects.create(
                supplier=Supplier.objects.get(pk=pk),
                amount=amount,
                method=method,
                reference=str(request.data.get("reference", ""))[:80],
                note=str(request.data.get("note", ""))[:300],
                created_by=request.user,
            )
            res = posting.post_supplier_payment(
                request.user,
                payment.id,
                key,
                shift_id=_open_shift_id() if method == "cash" else None,
            )
        return Response({"result": res.result, "replayed": res.replayed}, status=201)


class AdjustmentPostView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def post(self, request, pk):
        mark = alerts.stock_mark()
        res = posting.post_adjustment(request.user, pk, idempotency_key(request))
        alerts.on_stock_moved_after(mark)
        a = Adjustment.objects.select_related("product", "created_by").get(pk=pk)
        return Response(
            {"adjustment": adjustment_json(a), "result": res.result, "replayed": res.replayed}
        )


class AdjustmentReverseView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def post(self, request, pk):
        mark = alerts.stock_mark()
        res = posting.reverse_adjustment(  # سبب مرئي فقط: `null` كان يصير «None» (3-Y4)
            request.user, pk, _visible_text(request.data.get("reason")), idempotency_key(request)
        )
        alerts.on_stock_moved_after(mark)
        return Response({"result": res.result, "replayed": res.replayed})


class CountPostView(APIView):
    permission_classes = [P.perm("inventory.count")]

    def post(self, request, pk):
        from backend.inventory.models import InventoryCount

        mark = alerts.stock_mark()
        res = posting.post_inventory_count(request.user, pk, idempotency_key(request))
        alerts.on_stock_moved_after(mark)
        return Response(
            {
                "count": count_json(InventoryCount.objects.get(pk=pk)),
                "result": res.result,
                "replayed": res.replayed,
            }
        )


# ---------- إعادة التسعير الجمعي ----------


def _scope(data) -> dict:
    if data.get("category_id"):
        return {"category_id": str(data["category_id"])}
    if data.get("product_ids"):
        ids = data["product_ids"]
        if not isinstance(ids, list):  # رقم أو منطقي → 400 لا 500 (3-U5)
            raise ValidationError({"detail": "product_ids قائمة معرّفات"})
        return {"product_ids": [str(x) for x in ids]}
    if data.get("all"):
        return {"all": True}
    return {}


def _rule(data):
    return str(data.get("mode", "")), data.get("value"), data.get("rounding", 0)


def job_json(j: BulkRepriceJob) -> dict:
    scope_label = ""
    if j.scope.get("category_id"):
        c = Category.objects.filter(pk=j.scope["category_id"]).first()
        scope_label = c.name_ar if c else ""
    elif j.scope.get("product_ids"):
        scope_label = f"{len(j.scope['product_ids'])}"
    return {
        "id": str(j.id),
        "status": j.status,
        "scope": j.scope,
        "scope_label": scope_label,
        "mode": j.mode,
        "value": j.value,
        "rounding": j.rounding,
        "changes": j.changes,
        "note": j.note,
        "created_by": j.created_by.display_name,
        "created_at": j.created_at.isoformat(),
        "reversed_by": j.reversed_by.display_name if j.reversed_by else None,
        "reversed_at": j.reversed_at.isoformat() if j.reversed_at else None,
    }


class RepricePreviewView(APIView):
    permission_classes = [P.perm("catalog.reprice")]

    def post(self, request):
        mode, value, rounding = _rule(request.data)
        try:
            changes = reprice.preview(_scope(request.data), mode, value, rounding)
        except reprice.RepriceError as exc:
            return Response({"error": "invalid", "detail": str(exc)}, status=422)
        return Response({"count": len(changes), "changes": [c.__dict__ for c in changes]})


class RepriceJobsView(APIView):
    permission_classes = [P.perm("catalog.reprice")]

    def get(self, request):
        return Response(
            [
                job_json(j)
                for j in BulkRepriceJob.objects.select_related("created_by", "reversed_by")[:50]
            ]
        )

    def post(self, request):
        mode, value, rounding = _rule(request.data)
        # كتابة تجارية: مع الترويسة لا يضاعف التكرار الزيادة؛ دونها (استدعاءات قائمة) مفتاح لمرة
        key = request.META.get(IDEMPOTENCY_HEADER, "").strip()[:128] or uuid.uuid4().hex
        try:
            with transaction.atomic():
                job, replayed = reprice.apply_with_key(
                    request.user,
                    _scope(request.data),
                    mode,
                    value,
                    rounding,
                    note=str(request.data.get("note", "")),
                    idempotency_key=key,
                )
                if not replayed:
                    record(
                        request.user,
                        "catalog.reprice.apply",
                        "bulk_reprice",
                        job.id,
                        {"changes": job.changes},
                    )
        except reprice.RepriceError as exc:
            return Response({"error": "invalid", "detail": str(exc)}, status=422)
        return Response({**job_json(job), "replayed": replayed}, status=200 if replayed else 201)


class RepriceReverseView(APIView):
    permission_classes = [P.perm("catalog.reprice")]

    def post(self, request, pk):
        job = BulkRepriceJob.objects.get(pk=pk)
        reason = _visible_text(request.data.get("reason"))  # اختياري، لكن لا «None» (3-Y4)
        try:
            with transaction.atomic():
                report = reprice.reverse_report(request.user, job, reason)
                record(
                    request.user,
                    "catalog.reprice.reverse",
                    "bulk_reprice",
                    job.id,
                    {"restored": report["restored"], "reason": reason},
                )
        except reprice.PricesChangedSince as exc:
            return Response(
                {"error": "changed_since", "detail": str(exc), "changed": exc.changed}, status=409
            )
        except reprice.RepriceError as exc:
            return Response({"error": "invalid", "detail": str(exc)}, status=409)
        job.refresh_from_db()
        return Response({**job_json(job), "restored": report["restored"]})


# ---------- إعدادات المتجر المالية ----------


class StoreSettingsView(APIView):
    """السماح بالرصيد السالب: قرار مالك (staff.manage غير قابلة للتفويض)."""

    permission_classes = [P.perm("staff.manage", safe_allowed=P.READ_ALL)]

    def get(self, request):
        s = Store.objects.get()
        return Response({"allow_negative_stock": s.allow_negative_stock, "name": s.name})

    def put(self, request):
        s = Store.objects.get()
        if "allow_negative_stock" in request.data:
            s.allow_negative_stock = bool(request.data["allow_negative_stock"])
            s.save(update_fields=["allow_negative_stock"])
            record(
                request.user,
                "store.settings",
                "store",
                s.id,
                {"allow_negative_stock": s.allow_negative_stock},
            )
        return self.get(request)
