"""الأصناف، العملاء، الوردية، البيع، السداد، التحويلات، اللوحة، الطباعة."""

import datetime as dt
import logging
import uuid

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.models import RoleCode
from backend.accounts.permissions import has_perm
from backend.backup.models import BackupArtifact
from backend.cash.models import CashKind, CashMovement, Shift, ShiftStatus
from backend.catalog.models import Barcode, Product, Unit
from backend.core import store_settings
from backend.core.models import DocumentStatus
from backend.core.textnorm import normalize, normalized
from backend.inventory.models import StockBalance
from backend.ledger.models import CustomerReceipt, ReceiptKind, ReceivableEntry
from backend.ledger.position import compute_position, statement
from backend.parties.models import Customer
from backend.platform import printing
from backend.printing.receipt import render, to_escpos
from backend.printing.sale_receipt import sale_receipt
from backend.sales.models import BankStatus, PaymentMethod, Sale, SalePayment
from backend.services import posting

from . import bank_refs, pos_draft
from . import permissions as P
from .audit import record
from .auth import LoginError, verify_supervisor
from .common import idempotency_key, strict_int

log = logging.getLogger(__name__)


# ---------- الأصناف ----------


def product_json(p: Product, show_cost: bool = False) -> dict:
    bal = getattr(p, "balance", None)
    data = {
        "id": str(p.id),
        "sku": p.sku,
        "name_ar": p.name_ar,
        "name_en": p.name_en,
        "unit": {"code": p.base_unit_id, "name_ar": p.base_unit.name_ar},
        "sale_price": p.sale_price,
        "is_weighed": p.is_weighed,
        "is_active": p.is_active,
        "stock_milli": bal.qty_milli if bal else 0,
        "reorder_level_milli": p.reorder_level_milli,
        "barcodes": [b.code for b in p.barcodes.all()],
        "units": [
            {
                "id": str(u.id),
                "code": u.unit_id,
                "name_ar": u.unit.name_ar,
                "factor_milli": u.factor_milli,
                "sale_price": u.sale_price,
            }
            for u in p.units.all()
        ],
        "category_id": str(p.category_id) if getattr(p, "category_id", None) else None,
    }
    # التكلفة لا تظهر في أي رد لمن لا يملك cost.view (لا قيمة محجوبة في معاينة أو تلميح)
    if show_cost:
        data["avg_cost_milli"] = bal.avg_cost_milli if bal else 0
    return data


PRODUCTS_PAGE = 60  # تعرفه شاشة الأصناف: دفعة كاملة تعني أن هناك المزيد


def _products_qs():
    return Product.objects.select_related("base_unit", "balance").prefetch_related(
        "barcodes", "units__unit"
    )


class ProductCreateSerializer(serializers.Serializer):
    name_ar = serializers.CharField(max_length=160)
    sku = serializers.CharField(max_length=40)
    unit_name = serializers.CharField(max_length=40)
    sale_price = strict_int("سعر البيع", 1)
    is_weighed = serializers.BooleanField(default=False)
    barcode = serializers.CharField(max_length=64, required=False, allow_blank=True)
    opening_qty_milli = strict_int("الكمية الافتتاحية")
    opening_cost_milli = strict_int("تكلفة الوحدة")
    reorder_level_milli = strict_int("حد إعادة الطلب")


class ProductsView(APIView):
    permission_classes = [P.perm("catalog.manage", safe_allowed=P.READ_ALL)]

    def get(self, request):
        q = request.query_params.get("q", "").strip()
        qs = _products_qs().filter(is_active=True)
        if q:
            qs = (
                qs.alias(name_norm=normalized("name_ar"))
                .filter(
                    Q(name_norm__icontains=normalize(q)) | Q(sku__iexact=q) | Q(barcodes__code=q)
                )
                .distinct()
            )
        category = request.query_params.get("category", "")
        if category == "none":
            qs = qs.filter(category__isnull=True)
        elif category:
            try:
                qs = qs.filter(category_id=uuid.UUID(category))
            except ValueError:
                return Response({"error": "invalid", "detail": "فئة غير معروفة"}, status=422)
        offset = request.query_params.get("offset", "")
        start = int(offset) if offset.isascii() and offset.isdigit() and len(offset) < 10 else 0
        show = has_perm(request.user, "cost.view")
        page = qs.order_by("name_ar", "id")[start : start + PRODUCTS_PAGE]
        return Response([product_json(p, show) for p in page])

    def post(self, request):
        ser = ProductCreateSerializer(
            data={**request.data, "reorder_level_milli": request.data.get("reorder_level_milli", 0)}
        )
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        key = idempotency_key(request)
        if Product.objects.filter(sku=d["sku"]).exists():
            existing = _products_qs().get(sku=d["sku"])
            return Response(
                {
                    "error": "exists",
                    "detail": "الكود الداخلي مستخدم",
                    "product": product_json(existing),
                },
                status=409,
            )
        if d.get("barcode") and Barcode.objects.filter(code=d["barcode"]).exists():
            return Response({"error": "exists", "detail": "الباركود مسجّل لصنف آخر"}, status=409)
        unit_code = "u-" + d["unit_name"].strip()[:12]
        with transaction.atomic():
            unit, _ = Unit.objects.get_or_create(
                code=unit_code, defaults={"name_ar": d["unit_name"].strip()}
            )
            product = Product.objects.create(
                sku=d["sku"],
                name_ar=d["name_ar"],
                base_unit=unit,
                sale_price=d["sale_price"],
                is_weighed=d["is_weighed"],
                reorder_level_milli=d["reorder_level_milli"],
            )
            if d.get("barcode"):
                Barcode.objects.create(code=d["barcode"], product=product)
            if d["opening_qty_milli"]:
                posting.post_opening_stock(
                    request.user, product.id, d["opening_qty_milli"], d["opening_cost_milli"], key
                )
            record(
                request.user,
                "catalog.product.create",
                "product",
                product.id,
                {"name": product.name_ar, "code": product.sku, "sale_price": product.sale_price},
            )
        return Response(product_json(_products_qs().get(pk=product.pk)), status=201)


class ProductByBarcodeView(APIView):
    """باركود صنف أو وحدة، أو باركود ميزان (EAN-13 ببادئة 2x) يعيد الكمية المضمّنة."""

    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, code):
        from backend.catalog import scale
        from backend.core.models import Store

        bc = Barcode.objects.filter(code=code).select_related("product", "product_unit").first()
        if bc is not None and bc.product.is_active:
            return Response(
                {
                    **product_json(_products_qs().get(pk=bc.product_id)),
                    "product_unit_id": str(bc.product_unit_id) if bc.product_unit_id else None,
                }
            )
        store = Store.objects.first()
        if store is not None:
            parsed = scale.parse(
                code, store.scale_prefixes, store.scale_plu_digits, store.scale_value_mode
            )
            if parsed is not None:
                product = _products_qs().filter(scale_plu=parsed.plu, is_active=True).first()
                if product is not None:
                    return Response(
                        {
                            **product_json(product),
                            "product_unit_id": None,
                            "scale": {"mode": parsed.mode, "value": parsed.value},
                            "qty_milli": scale.qty_milli_for(parsed, product.sale_price),
                        }
                    )
        return Response(
            {"error": "not_found", "detail": "لم يُعثر على صنف بهذا الباركود"}, status=404
        )


# ---------- العملاء ----------


def customer_json(c: Customer, with_position=False) -> dict:
    data = {
        "id": str(c.id),
        "name": c.name,
        "phone": c.phone,
        "area": c.area,
        "note": c.note,
        "credit_allowed": c.credit_allowed,
        "credit_limit": c.credit_limit,
        "credit_days": c.credit_days,
        "credit_suspended": c.credit_suspended,
        "receivable": c.receivable_balance,
        "credit": c.credit_balance,
    }
    if with_position:
        pos = compute_position(c.id)
        today = timezone.localdate()
        overdue = (
            ReceivableEntry.objects.filter(
                customer=c, remaining__gt=0, reversed_by__isnull=True, due_date__lt=today
            ).aggregate(s=Sum("remaining"))["s"]
            or 0
        )
        data.update(
            {
                "receivable": pos.receivable,
                "credit": pos.credit,
                "pending_bank": pos.pending_bank,
                "overdue": overdue,
            }
        )
    return data


class CustomerSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    area = serializers.CharField(max_length=80, required=False, allow_blank=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    credit_allowed = serializers.BooleanField(default=False)
    credit_limit = strict_int("سقف الدين")
    credit_days = serializers.IntegerField(min_value=1, max_value=365, default=30)
    confirm_similar = serializers.BooleanField(default=False)


class CustomerUpdateSerializer(CustomerSerializer):
    """تعديل جزئي: الحقول المرسلة وحدها تتغير."""

    credit_suspended = serializers.BooleanField()


class CustomersView(APIView):
    permission_classes = [P.perm("customer.create", safe_allowed=P.READ_ALL)]

    def get(self, request):
        q = request.query_params.get("q", "").strip()
        qs = Customer.objects.filter(is_archived=False)
        if q:
            qs = qs.alias(name_norm=normalized("name")).filter(
                Q(name_norm__icontains=normalize(q)) | Q(phone__icontains=normalize(q))
            )
        if request.query_params.get("filter") == "debt":
            qs = qs.filter(receivable_balance__gt=0)
        today = timezone.localdate()
        overdue_ids = set(
            ReceivableEntry.objects.filter(
                remaining__gt=0, reversed_by__isnull=True, due_date__lt=today
            ).values_list("customer_id", flat=True)
        )
        if request.query_params.get("filter") == "overdue":
            qs = qs.filter(id__in=overdue_ids)
        rows = []
        for c in qs.order_by("-receivable_balance", "name")[:200]:
            row = customer_json(c)
            row["is_overdue"] = c.id in overdue_ids
            rows.append(row)
        totals = Customer.objects.filter(is_archived=False).aggregate(
            debt=Sum("receivable_balance"), credit=Sum("credit_balance")
        )
        return Response(
            {
                "results": rows,
                "total_debt": totals["debt"] or 0,
                "total_credit": totals["credit"] or 0,
                "overdue_count": len(overdue_ids),
            }
        )

    def post(self, request):
        ser = CustomerSerializer(
            data={**request.data, "credit_limit": request.data.get("credit_limit", 0)}
        )
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if (d["credit_allowed"] or d["credit_limit"]) and not has_perm(
            request.user, "customer.credit"
        ):
            return Response(
                {"error": "permission_denied", "detail": "تفعيل الآجل والسقف للمدير أو المالك"},
                status=403,
            )
        if not d["confirm_similar"]:
            similar = _similar_customers(d["name"], d.get("phone", ""))
            if similar.exists():
                return _similar_response(similar)
        d.pop("confirm_similar")
        with transaction.atomic():
            c = Customer.objects.create(**d)
            record(
                request.user,
                "customer.create",
                "customer",
                c.id,
                {
                    "name": c.name,
                    "phone": c.phone,
                    "credit_allowed": c.credit_allowed,
                    "credit_limit": c.credit_limit,
                },
            )
        return Response(customer_json(c, with_position=True), status=201)


def _similar_customers(name: str, phone: str, exclude_id=None):
    """عملاء بنفس الاسم أو الهاتف: تنبيه قبل الحفظ، لا دمج آلي."""
    qs = Customer.objects.filter(is_archived=False).filter(
        Q(name__iexact=name.strip()) | (Q(phone=phone) if phone else Q(pk__in=[]))
    )
    return qs.exclude(pk=exclude_id) if exclude_id else qs


def _similar_response(similar) -> Response:
    return Response(
        {
            "error": "similar",
            "detail": "يوجد عميل مشابه بنفس الاسم أو الهاتف. لا دمج آلي.",
            "similar": [customer_json(c) for c in similar[:5]],
        },
        status=409,
    )


class CustomerDetailView(APIView):
    """بيانات العميل للمشرف، والآجل والسقف لمن يملك `customer.credit` (المالك أو من فوّضه).

    كل تغيير يُسجَّل في سجل العمليات بالقيمة الجديدة والسابقة.
    """

    permission_classes = [P.roles(P.READ_ALL)]
    IDENTITY = ("name", "phone", "area", "note")
    CREDIT = ("credit_allowed", "credit_limit", "credit_suspended", "credit_days")

    def get(self, request, pk):
        c = Customer.objects.get(pk=pk)
        return Response(customer_json(c, with_position=True))

    def patch(self, request, pk):
        c = Customer.objects.get(pk=pk)
        may_credit = has_perm(request.user, "customer.credit")
        may_identity = request.user.role_id in P.SUPERVISOR
        if (
            not (may_credit or may_identity)
            or (any(f in request.data for f in self.IDENTITY) and not may_identity)
            or (any(f in request.data for f in self.CREDIT) and not may_credit)
        ):
            return Response(
                {"error": "permission_denied", "detail": "لا تملك صلاحية هذا الإجراء"}, status=403
            )
        ser = CustomerUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        confirmed = d.pop("confirm_similar", False)
        changes = {f: v for f, v in d.items() if getattr(c, f) != v}
        if ("name" in changes or "phone" in changes) and not confirmed:
            similar = _similar_customers(
                changes.get("name", ""), changes.get("phone", ""), exclude_id=c.pk
            )
            if similar.exists():
                return _similar_response(similar)
        if changes:
            payload = {"name": changes.get("name", c.name)}
            for field, value in changes.items():
                payload[field] = value
                payload[f"{field}_before"] = getattr(c, field)
                setattr(c, field, value)
            with transaction.atomic():
                # الحقول المتغيرة وحدها: الرصيدان المشتقان لا يُكتبان من نسخة قديمة في الذاكرة
                c.save(update_fields=list(changes))
                record(request.user, "customer.update", "customer", c.id, payload)
        return Response(customer_json(c, with_position=True))


class CustomerStatementView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk):
        c = Customer.objects.get(pk=pk)
        rows = statement(c.id)
        sale_ids = {r["ref"] for r in rows if r["type"] == "entry"}
        numbers = dict(Sale.objects.filter(id__in=sale_ids).values_list("id", "number"))
        receipt_ids = dict(CustomerReceipt.objects.filter(customer=c).values_list("number", "id"))
        for r in rows:
            if r["type"] == "entry":
                r["ref"] = numbers.get(_uuid(r["ref"]), r["ref"])
            else:
                r["id"] = str(receipt_ids.get(r["ref"], ""))
            r["at"] = r["at"].isoformat()
        pending = [
            {
                "id": str(p.id),
                "sale_number": p.sale.number,
                "amount": p.amount,
                "reference": p.reference,
                "received_by": p.received_by,
                "at": p.sale.posted_at.isoformat(),
                "duplicate_of": [
                    u["number"] for u in bank_refs.previous_uses(p.reference, exclude_payment=p.pk)
                ],
            }
            for p in SalePayment.objects.select_related("sale").filter(
                sale__customer=c,
                sale__status=DocumentStatus.POSTED,
                method=PaymentMethod.BANK,
                bank_status=BankStatus.PENDING,
            )
        ]
        open_entries = [
            {
                "id": str(e.id),
                "ref": numbers.get(e.source_id, ""),
                "amount": e.amount,
                "remaining": e.remaining,
                "due_date": e.due_date.isoformat(),
                "kind": e.kind,
            }
            for e in ReceivableEntry.objects.filter(
                customer=c, remaining__gt=0, reversed_by__isnull=True
            ).order_by("due_date", "sequence")
        ]
        return Response(
            {
                "customer": customer_json(c, with_position=True),
                "rows": rows,
                "pending_transfers": pending,
                "open_entries": open_entries,
            }
        )


def _uuid(value):
    import uuid

    try:
        return uuid.UUID(str(value))
    except ValueError:
        return value


class ReceiptCreateSerializer(serializers.Serializer):
    amount = strict_int("المبلغ", 1)
    method = serializers.ChoiceField(choices=["cash", "bank"])
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True)
    received_by = serializers.CharField(max_length=80, required=False, allow_blank=True)
    allocations = serializers.ListField(child=serializers.DictField(), required=False)
    confirm_duplicate_reference = serializers.BooleanField(default=False)


class CustomerReceiptsView(APIView):
    permission_classes = [P.perm("sale.post")]

    def post(self, request, pk):
        ser = ReceiptCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
        manual = []
        for a in d.get("allocations") or []:
            amount = a.get("amount")
            entry_id = str(a.get("entry_id") or "")
            if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
                raise ValidationError({"detail": "مبلغ التخصيص عدد صحيح موجب"})
            try:
                uuid.UUID(entry_id)
            except ValueError as exc:
                raise ValidationError({"detail": "معرّف القيد غير صالح"}) from exc
            manual.append((entry_id, amount))
        manual = manual or None
        key = idempotency_key(request)
        uses = bank_refs.previous_uses(d.get("reference", "")) if d["method"] == "bank" else []
        if uses and not d["confirm_duplicate_reference"] and not bank_refs.already_done(key):
            return bank_refs.duplicate_response(uses)
        res = posting.post_receipt(
            request.user,
            pk,
            d["amount"],
            d["method"],
            key,
            shift_id=shift.id if shift and d["method"] == "cash" else None,
            reference=d.get("reference", ""),
            received_by=d.get("received_by", ""),
            manual_allocations=manual,
        )
        if uses and not res.replayed:
            bank_refs.record_override(
                request.user,
                "customer_receipt",
                res.document_id,
                res.result.get("number"),
                d["reference"],
                uses,
            )
        return Response(
            {"id": str(res.document_id), "replayed": res.replayed, **res.result},
            status=200 if res.replayed else 201,
        )


class BankPaymentsView(APIView):
    permission_classes = [P.perm("bank.confirm", safe_allowed=P.READ_ALL)]

    def get(self, request):
        qs = SalePayment.objects.select_related("sale", "sale__customer").filter(
            method=PaymentMethod.BANK,
            bank_status=BankStatus.PENDING,
            sale__status=DocumentStatus.POSTED,
        )
        return Response(
            [
                {
                    "id": str(p.id),
                    "sale_number": p.sale.number,
                    "customer": p.sale.customer.name,
                    "customer_id": str(p.sale.customer_id),
                    "amount": p.amount,
                    "reference": p.reference,
                    "received_by": p.received_by,
                    "at": p.sale.posted_at.isoformat(),
                    "duplicate_of": [
                        u["number"]
                        for u in bank_refs.previous_uses(p.reference, exclude_payment=p.pk)
                    ],
                }
                for p in qs
            ]
        )


class BankDecisionView(APIView):
    permission_classes = [P.perm("bank.confirm")]

    def post(self, request, pk):
        decision = request.data.get("decision")
        key = idempotency_key(request)
        payment = SalePayment.objects.select_related("sale").filter(pk=pk).first()
        uses = (
            bank_refs.previous_uses(payment.reference, exclude_payment=payment.pk)
            if payment is not None and decision == BankStatus.CONFIRMED
            else []
        )
        if (
            uses
            and request.data.get(bank_refs.CONFIRM_FIELD) is not True
            and not bank_refs.already_done(key)
        ):
            return bank_refs.duplicate_response(uses)
        res = posting.confirm_bank_transfer(request.user, pk, decision, key)
        if uses and not res.replayed:
            bank_refs.record_override(
                request.user, "sale_payment", pk, payment.sale.number, payment.reference, uses
            )
        return Response({"replayed": res.replayed, **res.result})


# ---------- الوردية ----------


def _shift_preview(shift: Shift) -> dict:
    moves = shift.movements.all()

    def total(kind):
        return moves.filter(kind=kind).aggregate(s=Sum("amount"))["s"] or 0

    payments = SalePayment.objects.filter(sale__shift=shift, sale__reversal_of__isnull=True)

    def pay(method, **f):
        return payments.filter(method=method, **f).aggregate(s=Sum("amount"))["s"] or 0

    expected = moves.aggregate(s=Sum("amount"))["s"] or 0
    sales = Sale.objects.filter(shift=shift)
    return {
        "id": str(shift.id),
        "number": shift.number,
        "status": shift.status,
        "opened_at": shift.opened_at.isoformat(),
        "opened_by": shift.opened_by.display_name,
        "opened_by_id": str(shift.opened_by_id),
        "opening_cash": shift.opening_cash,
        "sales_count": sales.filter(reversal_of__isnull=True).count(),
        "sales_total": sales.aggregate(s=Sum("total"))["s"] or 0,
        "cash_sales": total(CashKind.SALE_CASH),
        "collections_cash": total(CashKind.COLLECTION_CASH),
        "refunds": total(CashKind.REFUND),
        "expenses": total(CashKind.EXPENSE),
        "withdrawals": total(CashKind.WITHDRAWAL),
        # دفعات الموردين النقدية تخرج من الدرج؛ بلا سطرها لا يُفسَّر النقد المتوقع (3-U1)
        "supplier_payments": total(CashKind.SUPPLIER_PAYMENT),
        "credit_sales": pay(PaymentMethod.CREDIT),
        "bank_pending": pay(PaymentMethod.BANK, bank_status=BankStatus.PENDING),
        "bank_confirmed": pay(PaymentMethod.BANK, bank_status=BankStatus.CONFIRMED),
        "expected_cash": expected,
    }


# ما يُحسب منه النقد المتوقع: لا يصل للكاشير قبل أن يعدّ الدرج بنفسه
DRAWER_FIELDS = (
    "cash_sales",
    "collections_cash",
    "refunds",
    "expenses",
    "withdrawals",
    "supplier_payments",
    "expected_cash",
)


def shift_for(user, shift: Shift) -> dict:
    """الوردية كما يراها المستخدم: المفتوحة بلا أرقام الدرج للكاشير حتى يُدخل المعدود."""
    data = _shift_preview(shift)
    if user.role_id == RoleCode.CASHIER and shift.status == ShiftStatus.OPEN:
        data.update(dict.fromkeys(DRAWER_FIELDS))
    return data


class CurrentShiftView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).select_related("opened_by").first()
        return Response({"shift": shift_for(request.user, shift) if shift else None})


class CountShiftView(APIView):
    """العدّ قبل الكشف: يُدخل الكاشير المعدود فيُسجَّل، ثم يظهر المتوقع والفرق.

    إعادة العدّ مسموحة (خطأ كتابة)، وكل مرة تُسجَّل فيرى المالك إن تغيّر الرقم بعد كشف الفرق.
    """

    permission_classes = [P.perm("shift.own")]

    def post(self, request, pk):
        counted = request.data.get("counted_cash")
        if isinstance(counted, bool) or not isinstance(counted, int) or counted < 0:
            return Response(
                {"error": "invalid", "detail": "المعدود عدد صحيح يُدخله الإنسان"}, status=422
            )
        shift = Shift.objects.select_related("opened_by").get(pk=pk)
        if shift.status != ShiftStatus.OPEN:
            return Response({"error": "shift_error", "detail": "الوردية مغلقة"}, status=409)
        if request.user.role_id == RoleCode.CASHIER and shift.opened_by_id != request.user.id:
            return Response(
                {"error": "permission_denied", "detail": "الوردية لكاشير آخر"}, status=403
            )
        preview = _shift_preview(shift)
        difference = counted - preview["expected_cash"]
        record(
            request.user,
            "shift.count",
            "shift",
            shift.id,
            {
                "number": shift.number,
                "counted_cash": counted,
                "expected_cash": preview["expected_cash"],
                "difference": difference,
            },
        )
        return Response({"shift": preview, "difference": difference})


class OpenShiftView(APIView):
    permission_classes = [P.perm("shift.own")]

    def post(self, request):
        amount = request.data.get("opening_cash")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            return Response({"error": "invalid", "detail": "الرصيد الافتتاحي عدد صحيح"}, status=422)
        res = posting.open_shift(request.user, amount, idempotency_key(request))
        shift = Shift.objects.select_related("opened_by").get(pk=res.document_id)
        return Response(
            {"shift": shift_for(request.user, shift), "replayed": res.replayed}, status=201
        )


class CloseShiftView(APIView):
    permission_classes = [P.perm("shift.own")]

    def post(self, request, pk):
        counted = request.data.get("counted_cash")
        if isinstance(counted, bool) or not isinstance(counted, int) or counted < 0:
            return Response(
                {"error": "invalid", "detail": "المعدود عدد صحيح يُدخله الإنسان"}, status=422
            )
        res = posting.close_shift(
            request.user,
            pk,
            counted,
            idempotency_key(request),
            reason=str(request.data.get("reason", "")),
        )
        backup = None
        if not res.replayed:
            from backend.alerts import engine as alerts

            from .views_backup import backup_after_shift_close

            alerts.on_shift_closed(Shift.objects.select_related("close").get(pk=pk))
            backup = backup_after_shift_close(request.user)
        return Response({"summary": res.result, "replayed": res.replayed, "backup": backup})


class ShiftDetailView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk):
        shift = Shift.objects.select_related("opened_by").get(pk=pk)
        data = shift_for(request.user, shift)
        if shift.status == ShiftStatus.CLOSED:
            data["close"] = {
                **shift.close.summary,
                "reason": shift.close.reason,
                "closed_by": shift.close.closed_by.display_name,
            }
        return Response(data)


# ---------- البيع ----------


class SaleLineSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    qty_milli = strict_int("الكمية", 1)
    product_unit_id = serializers.UUIDField(required=False, allow_null=True)
    discount = strict_int("الخصم", 0, required=False, default=0)


class SalePaymentSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=PaymentMethod.values)
    amount = strict_int("المبلغ")
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True)
    received_by = serializers.CharField(max_length=80, required=False, allow_blank=True)


class SaleCreateSerializer(serializers.Serializer):
    lines = SaleLineSerializer(many=True)
    payments = SalePaymentSerializer(many=True)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    supervisor = serializers.DictField(required=False)
    use_credit = serializers.BooleanField(default=False)
    discount = strict_int("الخصم", 0, required=False, default=0)  # خصم الفاتورة (أمر العمل 6.3)
    confirm_duplicate_reference = serializers.BooleanField(default=False)
    cart_id = serializers.CharField(max_length=64, required=False, allow_blank=True)


def sale_json(s: Sale) -> dict:
    return {
        "id": str(s.id),
        "number": s.number,
        "status": s.status,
        "total": s.total,
        "subtotal": s.subtotal,
        "discount": s.discount,
        "posted_at": s.posted_at.isoformat(),
        "posted_by": s.posted_by.display_name,
        "customer": {"id": str(s.customer_id), "name": s.customer.name} if s.customer_id else None,
        "reversal_of": str(s.reversal_of_id) if s.reversal_of_id else None,
        "lines": [
            {
                "name": ln.product.name_ar,
                "qty_milli": ln.qty_milli,
                "unit_price": ln.unit_price,
                "total": ln.total,
            }
            for ln in s.lines.select_related("product")
        ],
        "payments": [
            {
                "id": str(p.id),
                "method": p.method,
                "amount": p.amount,
                "bank_status": p.bank_status,
                "reference": p.reference,
            }
            for p in s.payments.all()
        ],
    }


class SalesView(APIView):
    permission_classes = [P.perm("sale.post", safe_allowed=P.READ_ALL)]

    def get(self, request):
        qs = Sale.objects.select_related("customer", "posted_by").order_by("-sequence")
        if request.query_params.get("shift") == "current":
            qs = qs.filter(shift__status=ShiftStatus.OPEN)
        return Response([sale_json(s) for s in qs[:50]])

    def post(self, request):
        key = idempotency_key(request)
        ser = SaleCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
        if shift is None:
            return Response(
                {"error": "shift_error", "detail": "افتح الوردية قبل البيع"}, status=422
            )
        bank_references = [
            p.get("reference", "") for p in d["payments"] if p["method"] == "bank" and p["amount"]
        ]
        uses = [u for ref in bank_references for u in bank_refs.previous_uses(ref)]
        if uses and not d["confirm_duplicate_reference"] and not bank_refs.already_done(key):
            return bank_refs.duplicate_response(uses)
        approved_by = None
        approval_reason = ""
        sup = d.get("supervisor")
        if sup:
            # وثيقة التصميم 10: اعتماد المشرف = رقمه السري + سبب؛ الواجهة تشترط السبب،
            # والخادم يسجّله مع من أجاز (اختياري هنا حفاظاً على عقد API القائم واختباراته)
            approval_reason = str(sup.get("reason", "")).strip()[:200]
            try:
                approved_by = verify_supervisor(
                    str(sup.get("username", "")), str(sup.get("pin", ""))
                )
            except LoginError as exc:
                return Response({"error": "supervisor_failed", "detail": exc.message}, status=403)
        data = posting.SaleInput(
            shift_id=str(shift.id),
            lines=[
                posting.LineInput(
                    product_id=str(ln["product_id"]),
                    qty_milli=ln["qty_milli"],
                    product_unit_id=str(ln["product_unit_id"])
                    if ln.get("product_unit_id")
                    else None,
                    discount=ln.get("discount", 0),
                )
                for ln in d["lines"]
            ],
            payments=[
                posting.PaymentInput(
                    method=p["method"],
                    amount=p["amount"],
                    reference=p.get("reference", ""),
                    received_by=p.get("received_by", ""),
                )
                for p in d["payments"]
                if p["amount"] > 0
            ],
            customer_id=str(d["customer_id"]) if d.get("customer_id") else None,
            note=d.get("note", ""),
            approved_by_id=str(approved_by.id) if approved_by else None,
            use_credit=d.get("use_credit", False),
            discount=d.get("discount", 0),
        )
        if d.get("cart_id"):
            pos_draft.mark_posting(d["cart_id"], key)
        res = posting.post_sale(request.user, data, key)
        sale = Sale.objects.select_related("customer", "posted_by").get(pk=res.document_id)
        if not res.replayed:
            from backend.alerts import engine as alerts

            alerts.on_sale_posted(
                sale, {**res.result, "approval_reason": approval_reason}, request.user
            )
            alerts.on_sale_below_cost(sale)
            if uses:
                bank_refs.record_override(
                    request.user, "sale", sale.id, sale.number, ", ".join(bank_references), uses
                )
            if approved_by is not None:
                record(
                    request.user,
                    "sale.supervisor_approval",
                    "sale",
                    sale.id,
                    {
                        "approved_by": approved_by.display_name,
                        "reason": approval_reason,
                        "number": sale.number,
                    },
                )
        return Response(
            {"sale": sale_json(sale), "result": res.result, "replayed": res.replayed},
            status=200 if res.replayed else 201,
        )


class SaleDetailView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk):
        return Response(sale_json(Sale.objects.select_related("customer", "posted_by").get(pk=pk)))


class ShiftPrintView(APIView):
    """ملخص وردية مغلقة على الطابعة الحرارية (القيم الثابتة كما حُفظت عند الإغلاق)."""

    permission_classes = [P.perm("shift.own")]

    def post(self, request, pk):
        from backend.printing.sale_receipt import shift_receipt

        shift = Shift.objects.select_related("close", "close__closed_by").get(pk=pk)
        if shift.status != ShiftStatus.CLOSED:
            return Response({"ok": False, "detail": "الوردية لم تُغلق بعد"}, status=422)
        prefs = store_settings.load()
        printer_id = request.data.get("printer_id") or prefs["printer_id"]
        paper = int(request.data.get("paper_mm") or prefs["paper_mm"])
        if not printer_id:
            return Response(
                {"ok": False, "detail": "لم تُحدَّد طابعة. اخترها من الإعدادات."}, status=422
            )
        if printer_id not in {p.id for p in printing.list_printers()}:
            return Response({"ok": False, "detail": "الطابعة غير متصلة أو غير موجودة"}, status=502)
        try:
            data = to_escpos(
                render(shift_receipt(shift, copy=bool(request.data.get("copy"))), paper)
            )
            detail = printing.send_raw(printer_id, data)
        except (printing.PrintError, ValueError) as exc:
            log.warning("shift print failed %s: %s", shift.number, exc)
            return Response({"ok": False, "detail": str(exc)}, status=502)
        return Response({"ok": True, "detail": detail})


class SalePrintView(APIView):
    """الطباعة بعد الحفظ وليست جزءاً منه: فشلها لا يمس الفاتورة."""

    permission_classes = [P.perm("sale.post")]

    def post(self, request, pk):
        sale = Sale.objects.select_related("customer", "posted_by").get(pk=pk)
        prefs = store_settings.load()
        printer_id = request.data.get("printer_id") or prefs["printer_id"]
        paper = int(request.data.get("paper_mm") or prefs["paper_mm"])
        if not printer_id:
            return Response(
                {"ok": False, "detail": "لم تُحدَّد طابعة. اخترها من الإعدادات."}, status=422
            )
        if printer_id not in {p.id for p in printing.list_printers()}:
            return Response({"ok": False, "detail": "الطابعة غير متصلة أو غير موجودة"}, status=502)
        try:
            data = to_escpos(render(sale_receipt(sale, copy=bool(request.data.get("copy"))), paper))
            detail = printing.send_raw(printer_id, data)
        except (printing.PrintError, ValueError) as exc:
            log.warning("sale print failed %s: %s", sale.number, exc)
            return Response({"ok": False, "detail": str(exc)}, status=502)
        return Response({"ok": True, "detail": detail})


class PrinterSettingsView(APIView):
    permission_classes = [P.roles(P.SUPERVISOR, safe_allowed=P.READ_ALL)]

    def get(self, request):
        prefs = store_settings.load()
        return Response(
            {
                "printer_id": prefs["printer_id"],
                "paper_mm": prefs["paper_mm"],
                "printers": [p.__dict__ for p in printing.list_printers()],
            }
        )

    def put(self, request):
        paper = request.data.get("paper_mm", 80)
        if paper not in (58, 80):
            return Response({"error": "invalid", "detail": "المقاس 58 أو 80"}, status=422)
        prefs = store_settings.update(
            printer_id=str(request.data.get("printer_id", "")), paper_mm=paper
        )
        return Response({"printer_id": prefs["printer_id"], "paper_mm": prefs["paper_mm"]})


# ---------- اللوحة ----------


class DashboardView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        today = timezone.localdate()
        start = timezone.make_aware(dt.datetime.combine(today, dt.time.min))
        sales_today = Sale.objects.filter(posted_at__gte=start, status__in=["posted", "reversed"])
        collections = CustomerReceipt.objects.filter(
            posted_at__gte=start, kind=ReceiptKind.COLLECTION
        )
        overdue = ReceivableEntry.objects.filter(
            remaining__gt=0, reversed_by__isnull=True, due_date__lt=today
        )
        low = StockBalance.objects.filter(
            product__is_active=True, product__reorder_level_milli__gt=0
        )
        low_count = sum(
            1 for b in low.select_related("product") if b.qty_milli <= b.product.reorder_level_milli
        )
        last = BackupArtifact.objects.order_by("-created_at").first()
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).select_related("opened_by").first()
        hours = None
        if last:
            hours = round((timezone.now() - last.created_at).total_seconds() / 3600, 1)
        return Response(
            {
                "as_of": timezone.now().isoformat(),
                "products": Product.objects.filter(is_active=True).count(),
                "customers": Customer.objects.filter(is_archived=False).count(),
                "sales_today": {
                    "count": sales_today.filter(reversal_of__isnull=True).count(),
                    "total": sales_today.aggregate(s=Sum("total"))["s"] or 0,
                },
                "collections_today": {
                    "count": collections.count(),
                    "total": collections.aggregate(s=Sum("amount"))["s"] or 0,
                },
                "receivables": Customer.objects.aggregate(s=Sum("receivable_balance"))["s"] or 0,
                "overdue": {
                    "customers": overdue.values("customer").distinct().count(),
                    "total": overdue.aggregate(s=Sum("remaining"))["s"] or 0,
                },
                "bank_pending": SalePayment.objects.filter(
                    method=PaymentMethod.BANK, bank_status=BankStatus.PENDING, sale__status="posted"
                ).aggregate(s=Sum("amount"))["s"]
                or 0,
                "low_stock": low_count,
                "last_backup": {
                    "at": last.created_at.isoformat(),
                    "hours_ago": hours,
                    "path": last.path,
                }
                if last
                else None,
                "backup_overdue": last is None or hours > 24,
                "shift": shift_for(request.user, shift) if shift else None,
                "cash_in_drawer": (
                    CashMovement.objects.filter(shift=shift).aggregate(s=Sum("amount"))["s"] or 0
                )
                if shift and request.user.role_id != RoleCode.CASHIER
                else None,
            }
        )
