"""المرحلة 4ب: الفواتير السابقة والمرتجع، الرصيد المقدم، الإعفاء، الأرصدة الافتتاحية، تقارير الديون.

كل كتابة عبر أوامر النواة. الأرقام المعروضة قبل الاعتماد (المتبقي القابل للرد، المدفوع) للعرض فقط؛
النواة تتحقق منها نهائياً عند الاعتماد.
"""

import datetime as dt

from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.alerts import engine as alerts
from backend.cash.models import Shift, ShiftStatus
from backend.core.models import AuditEvent, DocumentStatus
from backend.core.textnorm import normalize, normalized
from backend.ledger import aging
from backend.ledger.credit import available as credit_available
from backend.ledger.models import (
    CustomerCredit,
    CustomerReceipt,
    ReceiptAllocation,
    ReceiptKind,
    ReceivableEntry,
)
from backend.parties.models import Customer
from backend.sales.models import Sale, SalesReturn, SalesReturnLine
from backend.services import posting

from . import permissions as P
from .common import idempotency_key, strict_int
from .views_store import sale_json

PAYMENT_KINDS = (
    ReceiptKind.SALE_PAYMENT,
    ReceiptKind.COLLECTION,
    ReceiptKind.BANK_CONFIRMATION,
    ReceiptKind.CREDIT_APPLIED,
)


def _date(value, default):
    if not value:
        return default
    return dt.date.fromisoformat(str(value))


def _day_range(start: dt.date, end: dt.date):
    tz = timezone.get_current_timezone()
    return (
        timezone.make_aware(dt.datetime.combine(start, dt.time.min), tz),
        timezone.make_aware(dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min), tz),
    )


# ---------- الفواتير السابقة والمرتجع ----------


class SalesSearchView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        qs = Sale.objects.select_related("customer", "posted_by").filter(reversal_of__isnull=True)
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.alias(name_norm=normalized("customer__name")).filter(
                Q(number__icontains=q) | Q(name_norm__icontains=normalize(q))
            )
        return Response([sale_json(s) for s in qs.order_by("-sequence")[:50]])


def _return_info(sale: Sale) -> dict:
    """للعرض: الكمية القابلة للرد لكل بند، وغير المسدَّد، والمدفوع القابل للرد."""
    lines = []
    sale_lines = list(sale.lines.select_related("product", "product_unit__unit"))
    shares = posting._line_net_shares(sale, sale_lines)  # حصة البند بعد خصم الفاتورة
    for ln in sale_lines:
        # المتبقي بالوحدة الأساسية (يمكن رد عبوة من كرتونة)، ويُعرض بوحدة البيع أيضاً
        agg = SalesReturnLine.objects.filter(
            sale_line=ln, sales_return__status=DocumentStatus.POSTED
        ).aggregate(q=Sum("base_qty_milli"), a=Sum("amount"))
        returned_base, refunded = agg["q"] or 0, agg["a"] or 0
        factor = ln.unit_factor_milli or 1000
        returnable_base = ln.base_qty_milli - returned_base
        lines.append(
            {
                "id": str(ln.id),
                "product": ln.product.name_ar,
                "is_weighed": ln.product.is_weighed,
                "unit": ln.product_unit.unit.name_ar
                if ln.product_unit_id
                else ln.product.base_unit.name_ar,
                "base_unit": ln.product.base_unit.name_ar,
                "unit_factor_milli": factor,
                "qty_milli": ln.qty_milli,
                "base_qty_milli": ln.base_qty_milli,
                "returned_milli": returned_base * 1000 // factor,
                "returnable_milli": returnable_base * 1000 // factor,
                "returnable_base_milli": returnable_base,
                "unit_price": ln.unit_price,
                "total": ln.total,
                "net_total": shares[ln.id],
                "refunded": refunded,
            }
        )
    entry = None
    if sale.customer_id:
        entry = ReceivableEntry.objects.filter(
            source_type="sale", source_id=sale.id, kind="sale"
        ).first()
    unpaid = entry.remaining if entry else 0
    if entry is not None:
        paid = (
            ReceiptAllocation.objects.filter(
                entry=entry, receipt__kind__in=PAYMENT_KINDS
            ).aggregate(s=Sum("amount"))["s"]
            or 0
        )
    else:
        paid = sale.total
    refunded = SalesReturn.objects.filter(sale=sale, status=DocumentStatus.POSTED).aggregate(
        c=Sum("cash_refund"), r=Sum("customer_credit")
    )
    refundable = max(paid - (refunded["c"] or 0) - (refunded["r"] or 0), 0)
    returns = [
        {
            "id": str(r.id),
            "number": r.number,
            "total": r.total,
            "reduce_debt": r.reduce_debt,
            "cash_refund": r.cash_refund,
            "customer_credit": r.customer_credit,
            "reason": r.reason,
            "posted_at": r.posted_at.isoformat(),
            "posted_by": r.posted_by.display_name,
        }
        for r in SalesReturn.objects.filter(sale=sale)
        .select_related("posted_by")
        .order_by("sequence")
    ]
    pending_bank = sum(
        p.amount for p in sale.payments.all() if p.method == "bank" and p.bank_status == "pending"
    )
    return {
        "lines": lines,
        "unpaid": unpaid,
        "refundable": refundable,
        "pending_bank": pending_bank,
        "returns": returns,
        "has_customer": sale.customer_id is not None,
    }


class SaleReturnInfoView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk):
        sale = Sale.objects.select_related("customer", "posted_by").get(pk=pk)
        return Response({"sale": sale_json(sale), **_return_info(sale)})


def _return_lines(sale: Sale, d) -> list:
    """بنود المرتجع من الطلب بعد التحقق من شكلها: مدخل معطوب يرجع 400 لا 500 (3-S3)."""
    if not isinstance(d, dict):
        raise ValidationError({"detail": "طلب المرتجع كائن"})
    raw = d.get("lines")
    if raw is None:
        raw = []
    if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
        raise ValidationError({"detail": "بنود المرتجع قائمة من بنود"})
    line_ids = {str(i) for i in sale.lines.values_list("id", flat=True)}
    lines = []
    for x in raw:
        sale_line_id = str(x.get("sale_line_id") or "")
        if sale_line_id not in line_ids:
            raise ValidationError({"detail": "بند ليس من هذه الفاتورة"})
        for name in ("qty_milli", "base_qty_milli"):
            q = x.get(name)
            if q is not None and (isinstance(q, bool) or not isinstance(q, int)):
                raise ValidationError({"detail": "كمية المرتجع عدد صحيح بوحدة الألف"})
        lines.append(
            posting.ReturnLineInput(
                sale_line_id=sale_line_id,
                qty_milli=x.get("qty_milli"),
                base_qty_milli=x.get("base_qty_milli"),
            )
        )
    return lines


class SalesReturnQuoteView(APIView):
    """قيمة المرتجع المقترح كما سيحسبها الخادم عند الاعتماد؛ لا كتابة. الواجهة تعرضها ولا تحسبها."""

    permission_classes = [P.roles(P.READ_ALL)]

    def post(self, request, pk):
        sale = get_object_or_404(Sale, pk=pk)
        return Response(posting.quote_sales_return(sale.id, _return_lines(sale, request.data)))


class SalesReturnCreateView(APIView):
    permission_classes = [P.perm("sale.return")]

    def post(self, request, pk):
        d = request.data
        sale = get_object_or_404(Sale, pk=pk)
        lines = _return_lines(sale, d)
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
        data = posting.ReturnInput(
            sale_id=str(pk),
            lines=lines,
            reason=str(d.get("reason", "")),
            reduce_debt=d.get("reduce_debt", 0),
            cash_refund=d.get("cash_refund", 0),
            customer_credit=d.get("customer_credit", 0),
            shift_id=str(shift.id) if shift and d.get("cash_refund") else None,
        )
        mark = alerts.stock_mark()
        res = posting.post_sales_return(request.user, data, idempotency_key(request))
        alerts.on_stock_moved_after(mark)
        return Response(
            {"result": res.result, "id": str(res.document_id), "replayed": res.replayed},
            status=200 if res.replayed else 201,
        )


# ---------- الرصيد المقدم والإعفاء والرصيد الافتتاحي ----------


class ApplyCreditView(APIView):
    permission_classes = [P.perm("credit.apply")]

    def post(self, request, pk):
        amount = request.data.get("amount")
        res = posting.apply_customer_credit(
            request.user,
            pk,
            idempotency_key(request),
            amount=amount if amount not in (None, "") else None,
        )
        return Response({"result": res.result, "replayed": res.replayed})


class WaiveView(APIView):
    permission_classes = [P.perm("debt.waive")]

    def post(self, request, pk):
        res = posting.waive_debt(
            request.user,
            pk,
            request.data.get("amount"),
            str(request.data.get("reason", "")),
            idempotency_key(request),
        )
        return Response({"result": res.result, "replayed": res.replayed})


class ReverseReceiptView(APIView):
    """عكس سند تحصيل أو تطبيق رصيد أو إعفاء (عميل خاطئ، خطأ إدخال). النواة تفحص النوع والصلاحية."""

    permission_classes = [P.perm("sale.return")]

    def post(self, request, pk):
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
        receipt = CustomerReceipt.objects.get(pk=pk)
        res = posting.reverse_receipt(
            request.user,
            pk,
            str(request.data.get("reason", "")),
            idempotency_key(request),
            shift_id=shift.id if shift and receipt.method == "cash" else None,
        )
        return Response({"result": res.result, "replayed": res.replayed})


class OpeningBalanceView(APIView):
    permission_classes = [P.perm("opening_balance.post")]

    def post(self, request):
        d = request.data
        amount = strict_int("المبلغ", 1).to_internal_value(d.get("amount"))
        try:
            as_of = _date(d.get("as_of"), None)
            due = _date(d.get("due_date"), None)
        except ValueError:
            return Response({"error": "invalid", "detail": "تاريخ غير صالح"}, status=422)
        if as_of is None:
            return Response({"error": "invalid", "detail": "تاريخ البدء مطلوب"}, status=422)
        res = posting.post_opening_balance(
            request.user,
            idempotency_key(request),
            customer_id=d.get("customer_id") or None,
            supplier_id=d.get("supplier_id") or None,
            amount=amount,
            as_of=as_of,
            due_date=due,
            note=str(d.get("note", "")),
        )
        return Response(
            {"result": res.result, "replayed": res.replayed}, status=200 if res.replayed else 201
        )


class CustomerCreditInfoView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk):
        return Response({"available": credit_available(pk)})


# ---------- تقارير الديون (قراءة فقط) ----------


class AgingReportView(APIView):
    permission_classes = [P.perm("reports.view")]

    def get(self, request):
        as_of = _date(request.query_params.get("as_of"), timezone.localdate())
        report = aging.customer_aging(as_of)
        names = dict(
            Customer.objects.filter(id__in=report["customers"].keys()).values_list("id", "name")
        )
        rows = sorted(
            (
                {"customer_id": str(cid), "name": names.get(cid, ""), **vals}
                for cid, vals in report["customers"].items()
            ),
            key=lambda r: -r["total"],
        )
        return Response({"as_of": report["as_of"], "rows": rows, "totals": report["totals"]})


class CollectionsReportView(APIView):
    """التحصيل خلال الفترة حسب الموظف والوسيلة والنوع.

    ليس مبيعات. الإعفاءات والإشعارات الدائنة منفصلة.
    """

    permission_classes = [P.perm("reports.view")]

    def get(self, request):
        today = timezone.localdate()
        start = _date(request.query_params.get("from"), today)
        end = _date(request.query_params.get("to"), today)
        lo, hi = _day_range(start, end)
        qs = CustomerReceipt.objects.filter(posted_at__gte=lo, posted_at__lt=hi)
        by = (
            qs.values("kind", "method", "posted_by__display_name")
            .annotate(total=Sum("amount"), count=Count("id"))
            .order_by("kind", "method", "posted_by__display_name")
        )
        rows = [
            {
                "kind": r["kind"],
                "method": r["method"],
                "staff": r["posted_by__display_name"],
                "total": r["total"],
                "count": r["count"],
            }
            for r in by
        ]

        def total(*kinds):
            return sum(r["total"] for r in rows if r["kind"] in kinds)

        return Response(
            {
                "from": start.isoformat(),
                "to": end.isoformat(),
                "rows": rows,
                "summary": {
                    "collections": total(ReceiptKind.COLLECTION, ReceiptKind.BANK_CONFIRMATION),
                    "with_sale": total(ReceiptKind.SALE_PAYMENT),
                    "credit_applied": total(ReceiptKind.CREDIT_APPLIED),
                    "write_offs": total(ReceiptKind.WRITE_OFF),
                    "credit_notes": total(ReceiptKind.RETURN_CREDIT_NOTE),
                },
            }
        )


class CreditBalancesReportView(APIView):
    permission_classes = [P.perm("reports.view")]

    def get(self, request):
        qs = (
            CustomerCredit.objects.filter(remaining__gt=0)
            .values("customer_id", "customer__name")
            .annotate(total=Sum("remaining"))
            .order_by("-total")
        )
        rows = [
            {"customer_id": str(r["customer_id"]), "name": r["customer__name"], "total": r["total"]}
            for r in qs
        ]
        return Response(
            {
                "as_of": timezone.now().isoformat(),
                "rows": rows,
                "total": sum(r["total"] for r in rows),
            }
        )


class WriteOffsReportView(APIView):
    permission_classes = [P.perm("reports.view")]

    def get(self, request):
        qs = CustomerReceipt.objects.filter(kind=ReceiptKind.WRITE_OFF).select_related(
            "customer", "posted_by"
        )
        return Response(
            [
                {
                    "number": r.number,
                    "customer": r.customer.name,
                    "amount": r.amount,
                    "reason": r.reversal_reason,
                    "status": r.status,
                    "by": r.posted_by.display_name,
                    "at": r.posted_at.isoformat(),
                }
                for r in qs.order_by("-sequence")[:200]
            ]
        )


class OverLimitReportView(APIView):
    """بيوع اعتُمدت فوق سقف الدين: من سجل التدقيق (المعتمِد والأرقام وقت البيع)."""

    permission_classes = [P.perm("reports.view")]

    def get(self, request):
        from backend.accounts.models import User

        events = AuditEvent.objects.filter(
            action="sale.post", payload__has_key="approved_by"
        ).order_by("-sequence")[:200]
        approvers = dict(User.objects.values_list("id", "display_name"))
        rows = []
        for e in events:
            p = e.payload
            approver = p.get("approved_by")
            rows.append(
                {
                    "number": p.get("number"),
                    "at": e.created_at.isoformat(),
                    "cashier": e.actor.display_name if e.actor else "",
                    "approved_by": approvers.get(_uuid(approver), approver),
                    "debt_after": p.get("debt_after"),
                    "credit_limit": p.get("credit_limit"),
                }
            )
        return Response(rows)


def _uuid(value):
    import uuid

    try:
        return uuid.UUID(str(value))
    except ValueError:
        return value


def _print(request, data_builder, obj):
    from backend.core import store_settings
    from backend.platform import printing
    from backend.printing.receipt import render, to_escpos

    prefs = store_settings.load()
    printer_id = request.data.get("printer_id") or prefs["printer_id"]
    if not printer_id:
        return Response({"ok": False, "detail": "لم تُحدَّد طابعة. اخترها من الإعدادات."}, status=422)
    if printer_id not in {p.id for p in printing.list_printers()}:
        return Response({"ok": False, "detail": "الطابعة غير متصلة أو غير موجودة"}, status=502)
    try:
        payload = to_escpos(
            render(data_builder(obj, copy=bool(request.data.get("copy"))), int(prefs["paper_mm"]))
        )
        detail = printing.send_raw(printer_id, payload)
    except (printing.PrintError, ValueError) as exc:
        return Response({"ok": False, "detail": str(exc)}, status=502)
    return Response({"ok": True, "detail": detail})


class ReceiptPrintView(APIView):
    permission_classes = [P.perm("sale.post")]

    def post(self, request, pk):
        from backend.printing.sale_receipt import payment_receipt

        receipt = CustomerReceipt.objects.select_related("customer", "posted_by").get(pk=pk)
        return _print(request, payment_receipt, receipt)


class ReturnPrintView(APIView):
    permission_classes = [P.perm("sale.post")]

    def post(self, request, pk):
        from backend.printing.sale_receipt import return_receipt

        ret = SalesReturn.objects.select_related("sale__customer", "posted_by").get(pk=pk)
        return _print(request, return_receipt, ret)
