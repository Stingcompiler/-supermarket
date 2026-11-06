"""أوامر الاعتماد — المسار الوحيد الذي يغيّر البيانات التجارية (ملف محمي — Fable فقط).

كل أمر: معاملة واحدة (`transaction_mode=IMMEDIATE` يأخذ قفل الكتابة الوحيد في SQLite)،
`idempotency_key` إلزامي، تسلسل عام، سجل تدقيق، وأرصدة مشتقة تُحدَّث داخل المعاملة.
لا signals. لا select_for_update.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from backend.accounts.models import RoleCode, User
from backend.accounts.permissions import discount_limit_permille, has_perm
from backend.cash.models import (
    CashKind,
    CashMovement,
    CashOut,
    CashOutKind,
    Shift,
    ShiftClose,
    ShiftStatus,
)
from backend.catalog.models import Product, ProductUnit
from backend.core import runtime
from backend.core.models import DocumentStatus, Store
from backend.core.money import MILLI, check_amount, check_milli, line_total, round_to_pound
from backend.inventory import costing
from backend.inventory.models import (
    Adjustment,
    AdjustmentReason,
    InventoryCount,
    InventoryCountLine,
    MovementKind,
    StockBalance,
    StockMovement,
)
from backend.ledger import allocation, payables
from backend.ledger import credit as credit_ledger
from backend.ledger.models import (
    CustomerCredit,
    CustomerCreditUse,
    CustomerReceipt,
    EntryKind,
    OpeningBalance,
    ReceiptAllocation,
    ReceiptKind,
    ReceiptMethod,
    ReceivableEntry,
)
from backend.ledger.position import compute_position
from backend.parties.models import Customer, Supplier
from backend.purchases.models import (
    Purchase,
    PurchaseLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierPayment,
)
from backend.sales.models import (
    BankStatus,
    PaymentMethod,
    Sale,
    SaleLine,
    SalePayment,
    SalesReturn,
    SalesReturnLine,
)

from ._tx import PostResult, audit, next_number, next_sequence, run_idempotent
from .exceptions import (
    AlreadyReversed,
    CreditLimitExceeded,
    DiscountLimitExceeded,
    InsufficientStock,
    InvalidDocument,
    PermissionDeniedError,
    ShiftError,
)

# ---------- مدخلات ----------


@dataclass(frozen=True)
class LineInput:
    product_id: str
    qty_milli: int
    product_unit_id: str | None = None
    unit_price: int | None = None  # None = سعر الكتالوج وقت الاعتماد
    discount: int = 0


@dataclass(frozen=True)
class PaymentInput:
    method: str  # cash | bank | credit
    amount: int
    reference: str = ""
    received_by: str = ""


@dataclass(frozen=True)
class SaleInput:
    shift_id: str
    lines: list[LineInput]
    payments: list[PaymentInput]
    customer_id: str | None = None
    discount: int = 0
    note: str = ""
    approved_by_id: str | None = None  # مشرف أجاز تجاوز السقف
    use_credit: bool = False  # تطبيق الرصيد المقدم للعميل على هذه الفاتورة

    def payload(self) -> dict:
        return {
            "shift_id": self.shift_id,
            "lines": [ln.__dict__ for ln in self.lines],
            "payments": [p.__dict__ for p in self.payments],
            "customer_id": self.customer_id,
            "discount": self.discount,
            "note": self.note,
            "approved_by_id": self.approved_by_id,
            "use_credit": self.use_credit,
        }


@dataclass
class PostedSale:
    sale: Sale
    lines: list[SaleLine] = field(default_factory=list)


# ---------- أدوات داخلية ----------


def _require_perm(actor: User, code: str, action: str) -> None:
    """صلاحية من المصفوفة (المالك دائماً، ثم تفويض المستخدم، ثم الدور)."""
    if not has_perm(actor, code):
        raise PermissionDeniedError(f"لا صلاحية: {action}", permission=code)


def _approver_ok(approver: User | None, code: str) -> bool:
    return approver is not None and approver.is_active and has_perm(approver, code)


def _now(now: dt.datetime | None) -> dt.datetime:
    return now or timezone.now()


def _open_shift(shift_id) -> Shift:
    shift = Shift.objects.filter(pk=shift_id).first()
    if shift is None or shift.status != ShiftStatus.OPEN:
        raise ShiftError("لا توجد وردية مفتوحة بهذا المعرّف")
    return shift


def _is_reversed(entry: ReceivableEntry) -> bool:
    return ReceivableEntry.objects.filter(reversal_of=entry).exists()


def _balance(product: Product) -> StockBalance:
    balance, _ = StockBalance.objects.get_or_create(product=product)
    return balance


def _assert_no_open_count(products) -> None:
    """كل حركة مخزون على صنف في جلسة جرد مفتوحة ممنوعة حتى تُعتمد الجلسة أو تُلغى (D-120).

    اعتماد الجرد يحسب الفرق على الرصيد الحالي؛ لو مرّ شراء أو مرتجع أو تسوية أثناء الجلسة
    لشُطب عند الاعتماد كأنه فقد. لذلك القفل على كل الحركات لا على البيع وحده.
    """
    locked = set(
        InventoryCountLine.objects.filter(
            count__status="draft", product_id__in=[p.id for p in products]
        ).values_list("product__name_ar", flat=True)
    )
    if locked:
        raise InvalidDocument(
            "الصنف في جلسة جرد مفتوحة؛ أكمل الجرد أولاً: " + "، ".join(sorted(locked))
        )


def _refresh_customer(customer: Customer) -> None:
    pos = compute_position(customer.id)
    customer.receivable_balance = pos.receivable
    customer.credit_balance = pos.credit
    customer.save(update_fields=["receivable_balance", "credit_balance"])


def _cash_movement(shift: Shift, kind: str, amount: int, doc_type: str, doc_id, actor: User):
    return CashMovement.objects.create(
        shift=shift,
        sequence=next_sequence(),
        run_id=runtime.RUN_ID,
        kind=kind,
        amount=amount,
        document_type=doc_type,
        document_id=doc_id,
        created_by=actor,
    )


def _new_receipt(
    *,
    customer,
    kind,
    method,
    amount,
    actor,
    now,
    shift=None,
    reference="",
    received_by="",
    source_type="",
    source_id=None,
    reversal_of=None,
    reason="",
) -> CustomerReceipt:
    return CustomerReceipt.objects.create(
        number=next_number("RCT"),
        status=DocumentStatus.POSTED,
        sequence=next_sequence(),
        run_id=runtime.RUN_ID,
        created_by=actor,
        posted_by=actor,
        posted_at=now,
        customer=customer,
        kind=kind,
        method=method,
        amount=amount,
        reference=reference,
        received_by=received_by,
        shift=shift,
        source_type=source_type,
        source_id=source_id,
        reversal_of=reversal_of,
        reversal_reason=reason,
    )


# ---------- الوردية ----------


def open_shift(actor: User, opening_cash: int, idempotency_key: str, now=None) -> PostResult:
    _require_perm(actor, "shift.own", "فتح وردية")
    check_amount(opening_cash, name="opening_cash")
    now = _now(now)

    def do():
        if Shift.objects.filter(status=ShiftStatus.OPEN).exists():
            raise ShiftError("توجد وردية مفتوحة بالفعل؛ أغلقها أولاً")
        shift = Shift.objects.create(
            number=next_number("SHF"),
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            opened_by=actor,
            opened_at=now,
            opening_cash=opening_cash,
        )
        _cash_movement(shift, CashKind.OPENING, opening_cash, "shift", shift.id, actor)
        audit(actor, "shift.open", "shift", shift.id, {"opening_cash": opening_cash})
        return shift.id, {"number": shift.number}

    return run_idempotent(idempotency_key, "open_shift", {"opening_cash": opening_cash}, do)


def close_shift(
    actor: User, shift_id, counted_cash: int, idempotency_key: str, reason: str = "", now=None
) -> PostResult:
    _require_perm(actor, "shift.own", "إغلاق وردية")
    check_amount(counted_cash, name="counted_cash")
    now = _now(now)
    payload = {"shift_id": str(shift_id), "counted_cash": counted_cash, "reason": reason}

    def do():
        shift = _open_shift(shift_id)
        if actor.role_id == RoleCode.CASHIER and shift.opened_by_id != actor.id:
            raise PermissionDeniedError("الكاشير يغلق ورديته هو فقط")
        movements = list(shift.movements.all())
        expected = sum(m.amount for m in movements)
        difference = counted_cash - expected
        if difference != 0 and not reason.strip():
            raise InvalidDocument("فرق الوردية يحتاج سبباً إلزامياً", difference=difference)
        sales = list(
            shift.sales.filter(status__in=[DocumentStatus.POSTED, DocumentStatus.REVERSED])
        )
        sale_ids = [s.id for s in sales if s.reversal_of_id is None]
        payments = SalePayment.objects.filter(sale_id__in=sale_ids)

        def _sum(kind):
            return sum(m.amount for m in movements if m.kind == kind)

        def _pay(method, **flt):
            return sum(p.amount for p in payments.filter(method=method, **flt))

        summary = {
            "shift_number": shift.number,
            "opened_at": shift.opened_at.isoformat(),
            "closed_at": now.isoformat(),
            "opening_cash": shift.opening_cash,
            "sales_count": len([s for s in sales if s.reversal_of_id is None]),
            "sales_total": sum(s.total for s in sales),  # العكوس سالبة فتُخصم
            "cash_sales": _sum(CashKind.SALE_CASH),
            "collections_cash": _sum(CashKind.COLLECTION_CASH),
            "refunds": _sum(CashKind.REFUND),
            "expenses": _sum(CashKind.EXPENSE),
            "withdrawals": _sum(CashKind.WITHDRAWAL),
            "supplier_payments": _sum(CashKind.SUPPLIER_PAYMENT),  # كل حركة في الدرج لها سطر (3-U1)
            "credit_sales": _pay(PaymentMethod.CREDIT),
            "bank_pending": _pay(PaymentMethod.BANK, bank_status=BankStatus.PENDING),
            "bank_confirmed": _pay(PaymentMethod.BANK, bank_status=BankStatus.CONFIRMED),
            "bank_rejected": _pay(PaymentMethod.BANK, bank_status=BankStatus.REJECTED),
            "expected_cash": expected,
            "counted_cash": counted_cash,
            "difference": difference,
        }
        ShiftClose.objects.create(
            shift=shift,
            expected_cash=expected,
            counted_cash=counted_cash,
            difference=difference,
            reason=reason,
            summary=summary,
            closed_by=actor,
            closed_at=now,
        )
        shift.status = ShiftStatus.CLOSED
        shift.closed_at = now
        shift.save(update_fields=["status", "closed_at"])
        audit(actor, "shift.close", "shift", shift.id, summary)
        return shift.id, summary

    return run_idempotent(idempotency_key, "close_shift", payload, do)


# ---------- المخزون الافتتاحي ----------


def post_opening_stock(
    actor: User, product_id, qty_milli: int, cost_milli: int, idempotency_key: str, now=None
) -> PostResult:
    # الرصيد الافتتاحي يضع تكلفة المخزون، فهو من «المشتريات والتكلفة» (أمر العمل 5) لا من الجرد
    _require_perm(actor, "purchase.manage", "رصيد مخزون افتتاحي")
    check_milli(qty_milli)
    check_milli(cost_milli, name="cost_milli")
    payload = {"product_id": str(product_id), "qty_milli": qty_milli, "cost_milli": cost_milli}

    def do():
        product = Product.objects.get(pk=product_id)
        if not product.is_weighed and qty_milli % MILLI:
            raise InvalidDocument("الصنف غير الموزون يقبل مضاعفات الوحدة فقط")
        _assert_no_open_count([product])
        balance = _balance(product)
        new = costing.receive(
            costing.Balance(balance.qty_milli, balance.avg_cost_milli), qty_milli, cost_milli
        )
        movement = StockMovement.objects.create(
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            product=product,
            qty_milli=qty_milli,
            cost_milli=cost_milli,
            kind=MovementKind.OPENING,
            document_type="opening_stock",
            document_id=product.id,
            created_by=actor,
        )
        balance.qty_milli, balance.avg_cost_milli = new.qty_milli, new.avg_cost_milli
        balance.save()
        audit(actor, "stock.opening", "product", product.id, payload)
        return movement.id, {"qty_milli": new.qty_milli, "avg_cost_milli": new.avg_cost_milli}

    return run_idempotent(idempotency_key, "opening_stock", payload, do)


# ---------- البيع ----------


def _prepare_lines(lines: list[LineInput]) -> list[dict]:
    if not lines:
        raise InvalidDocument("الفاتورة بلا بنود")
    prepared = []
    for i, line in enumerate(lines, 1):
        check_milli(line.qty_milli)
        check_amount(line.discount, name="discount")
        if line.qty_milli == 0:
            raise InvalidDocument(f"البند {i}: الكمية صفر")
        product = Product.objects.get(pk=line.product_id)
        if not product.is_active:
            raise InvalidDocument(f"الصنف {product.name_ar} مؤرشف")
        unit = None
        factor = MILLI
        price = product.sale_price
        if line.product_unit_id:
            unit = ProductUnit.objects.get(pk=line.product_unit_id, product=product)
            factor, price = unit.factor_milli, unit.sale_price
        if line.unit_price is not None:
            price = check_amount(line.unit_price, name="unit_price")
        if not product.is_weighed and line.qty_milli % MILLI:
            raise InvalidDocument(f"البند {i}: الصنف غير الموزون يقبل أعداداً صحيحة فقط")
        base_qty = line.qty_milli * factor // MILLI
        gross = line_total(line.qty_milli, price)
        if line.discount > gross:
            raise InvalidDocument(f"البند {i}: الخصم أكبر من قيمة البند")
        prepared.append(
            {
                "line_no": i,
                "product": product,
                "unit": unit,
                "factor": factor,
                "qty": line.qty_milli,
                "base_qty": base_qty,
                "price": price,
                "discount": line.discount,
                "total": gross - line.discount,
            }
        )
    return prepared


def _check_credit(customer: Customer, new_debt: int, approver: User | None) -> dict:
    pos = compute_position(customer.id)
    before = pos.receivable
    after = before + new_debt
    info = {
        "debt_before": before,
        "debt_added": new_debt,
        "debt_after": after,
        "credit_limit": customer.credit_limit,
    }
    if new_debt <= 0:
        return info
    if not customer.credit_allowed or customer.credit_suspended:
        raise CreditLimitExceeded("الآجل غير مفعّل لهذا العميل", **info)
    if after > customer.credit_limit:
        if not _approver_ok(approver, "sale.over_credit_limit"):
            raise CreditLimitExceeded("تجاوز سقف الدين يحتاج اعتماد مشرف", **info)
        info["approved_by"] = str(approver.id)
    return info


def _check_discount(actor: User, prepared: list[dict], invoice_discount: int, approver) -> dict:
    """أمر العمل 6.3: الخصم ضمن حد الدور؛ فوقه اعتماد من يملك `sale.discount_over_limit`.

    النسبة = (خصوم البنود + خصم الفاتورة) ÷ قيمة الفاتورة قبل أي خصم. من يملك الصلاحية بنفسه
    يُسجَّل معتمداً لتجاوزه. يعيد ما يُحفظ في نتيجة الاعتماد وسجل التدقيق.
    """
    gross = sum(ln["total"] + ln["discount"] for ln in prepared)
    discount = sum(ln["discount"] for ln in prepared) + invoice_discount
    limit = discount_limit_permille(actor.role_id)
    info = {"discount_total": discount, "discount_limit_permille": limit}
    if discount <= 0 or gross <= 0:
        return info
    permille = discount * MILLI // gross
    info["discount_permille"] = permille
    if discount * MILLI <= gross * limit:
        return info
    if _approver_ok(actor, "sale.discount_over_limit"):
        info["discount_approved_by"] = str(actor.id)
        return info
    if not _approver_ok(approver, "sale.discount_over_limit"):
        raise DiscountLimitExceeded("الخصم فوق حد الدور ويحتاج اعتماد مشرف", **info)
    info["discount_approved_by"] = str(approver.id)
    return info


def post_sale(actor: User, data: SaleInput, idempotency_key: str, now=None) -> PostResult:
    _require_perm(actor, "sale.post", "بيع")
    now = _now(now)
    check_amount(data.discount, name="discount")
    for p in data.payments:
        check_amount(p.amount, name="payment.amount")
        if p.method not in PaymentMethod.values:
            raise InvalidDocument(f"وسيلة دفع غير معروفة: {p.method}")

    def do():
        shift = _open_shift(data.shift_id)
        prepared = _prepare_lines(data.lines)
        subtotal = sum(ln["total"] for ln in prepared)
        if data.discount > subtotal:
            raise InvalidDocument("خصم الفاتورة أكبر من الإجمالي")
        total = subtotal - data.discount
        paid = sum(p.amount for p in data.payments)
        if paid != total:
            raise InvalidDocument("مجموع الدفعات لا يساوي الإجمالي", total=total, paid=paid)

        approver = (
            User.objects.filter(pk=data.approved_by_id).first() if data.approved_by_id else None
        )
        discount_info = _check_discount(actor, prepared, data.discount, approver)

        cash_part = sum(p.amount for p in data.payments if p.method == PaymentMethod.CASH)
        bank_part = sum(p.amount for p in data.payments if p.method == PaymentMethod.BANK)
        credit_part = sum(p.amount for p in data.payments if p.method == PaymentMethod.CREDIT)
        for p in data.payments:
            if p.method == PaymentMethod.BANK and not p.reference.strip():
                raise InvalidDocument("تحويل بنكك يحتاج مرجعاً")

        customer = None
        credit_info = {}
        if data.customer_id:
            customer = Customer.objects.get(pk=data.customer_id, is_archived=False)
        if (credit_part or bank_part) and customer is None:
            raise InvalidDocument("الآجل والتحويل المعلّق يحتاجان عميلاً معروفاً")
        if customer is not None:
            # المعلّق يُعامل ديناً حتى يُؤكَّد؛ الرصيد المقدم المطبَّق يخفّض ما سيُضاف
            offset = min(credit_ledger.available(customer.id), total) if data.use_credit else 0
            credit_info = _check_credit(
                customer, max(credit_part + bank_part - offset, 0), approver
            )

        # قفل البيع على أصناف جلسة جرد مفتوحة (أمر العمل 6.2)
        _assert_no_open_count([ln["product"] for ln in prepared])

        # المخزون: فحص الكفاية ثم الصرف بالمتوسط الحالي؛ السالب بإعداد المتجر واعتماد مشرف
        store = Store.objects.first()
        allow_negative = bool(store and store.allow_negative_stock) and _approver_ok(
            approver, "sale.negative_stock"
        )
        balances = {}
        for ln in prepared:
            bal = balances.setdefault(ln["product"].id, _balance(ln["product"]))
            try:
                new, cost = costing.issue(
                    costing.Balance(bal.qty_milli, bal.avg_cost_milli),
                    ln["base_qty"],
                    allow_negative=allow_negative,
                )
            except costing.InsufficientStockError as exc:
                raise InsufficientStock(
                    f"الكمية غير متوفرة: {ln['product'].name_ar}",
                    product_id=str(ln["product"].id),
                    available=exc.available,
                    requested=exc.requested,
                ) from exc
            ln["provisional"] = bal.qty_milli < ln["base_qty"]
            bal.qty_milli = new.qty_milli
            ln["cost"] = cost
        # من أجاز البيع بالسالب يُسجَّل في نتيجة الاعتماد وتدقيقه (أمر العمل 6.2)
        negative_products = [ln["product"].name_ar for ln in prepared if ln["provisional"]]
        negative_info = (
            {
                "negative_stock_approved_by": str(approver.id),
                "negative_stock_products": negative_products,
            }
            if negative_products
            else {}
        )

        sale = Sale.objects.create(
            number=next_number("SAL"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            customer=customer,
            shift=shift,
            subtotal=subtotal,
            discount=data.discount,
            total=total,
            note=data.note,
        )
        for ln in prepared:
            SaleLine.objects.create(
                sale=sale,
                line_no=ln["line_no"],
                product=ln["product"],
                product_unit=ln["unit"],
                qty_milli=ln["qty"],
                unit_factor_milli=ln["factor"],
                base_qty_milli=ln["base_qty"],
                unit_price=ln["price"],
                discount=ln["discount"],
                total=ln["total"],
                cost_milli=ln["cost"],
                cost_provisional=ln["provisional"],
            )
            StockMovement.objects.create(
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                product=ln["product"],
                qty_milli=-ln["base_qty"],
                cost_milli=ln["cost"],
                kind=MovementKind.SALE,
                document_type="sale",
                document_id=sale.id,
                created_by=actor,
            )
        for bal in balances.values():
            bal.save()

        entry = None
        if customer is not None:
            entry = ReceivableEntry.objects.create(
                customer=customer,
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                kind=EntryKind.SALE,
                amount=total,
                remaining=total,
                due_date=(now + dt.timedelta(days=customer.credit_days)).date(),
                source_type="sale",
                source_id=sale.id,
            )

        for p in data.payments:
            payment = SalePayment.objects.create(
                sale=sale,
                method=p.method,
                amount=p.amount,
                reference=p.reference,
                received_by=p.received_by,
                bank_status=BankStatus.PENDING if p.method == PaymentMethod.BANK else None,
            )
            if p.method == PaymentMethod.CASH and p.amount:
                _cash_movement(shift, CashKind.SALE_CASH, p.amount, "sale", sale.id, actor)
                if entry is not None:
                    receipt = _new_receipt(
                        customer=customer,
                        kind=ReceiptKind.SALE_PAYMENT,
                        method=ReceiptMethod.CASH,
                        amount=p.amount,
                        actor=actor,
                        now=now,
                        shift=shift,
                        source_type="sale",
                        source_id=sale.id,
                    )
                    allocation.allocate_to_entry(receipt, entry, p.amount, next_sequence)
                    payment.receipt = receipt
                    payment.save(update_fields=["receipt"])

        credit_used = 0
        if customer is not None and data.use_credit and entry is not None and entry.remaining > 0:
            avail = credit_ledger.available(customer.id)
            if avail > 0:
                receipt = _new_receipt(
                    customer=customer,
                    kind=ReceiptKind.CREDIT_APPLIED,
                    method=ReceiptMethod.CREDIT,
                    amount=min(avail, entry.remaining),
                    actor=actor,
                    now=now,
                    source_type="sale",
                    source_id=sale.id,
                )
                credit_used = credit_ledger.consume(
                    customer.id, receipt, receipt.amount, next_sequence
                )
                allocation.allocate_to_entry(receipt, entry, credit_used, next_sequence)
        if customer is not None:
            _refresh_customer(customer)
        result = {
            "credit_used": credit_used,
            "number": sale.number,
            "total": total,
            "cash": cash_part,
            "bank_pending": bank_part,
            "credit": credit_part,
            **credit_info,
            **discount_info,
            **negative_info,
        }
        audit(actor, "sale.post", "sale", sale.id, result)
        return sale.id, result

    return run_idempotent(idempotency_key, "post_sale", data.payload(), do)


def confirm_bank_transfer(
    actor: User, payment_id, decision: str, idempotency_key: str, now=None
) -> PostResult:
    """تأكيد/رفض تحويل بنكك معلّق. التأكيد وحده يطفئ الدين (سند تأكيد مخصَّص على الفاتورة)."""
    _require_perm(actor, "bank.confirm", "تأكيد تحويل")
    if decision not in (BankStatus.CONFIRMED, BankStatus.REJECTED):
        raise InvalidDocument("القرار confirmed أو rejected")
    now = _now(now)
    payload = {"payment_id": str(payment_id), "decision": decision}

    def do():
        payment = SalePayment.objects.select_related("sale", "sale__customer").get(pk=payment_id)
        if payment.method != PaymentMethod.BANK or payment.bank_status != BankStatus.PENDING:
            raise InvalidDocument("الدفعة ليست تحويلاً معلّقاً")
        if payment.sale.status != DocumentStatus.POSTED:
            raise InvalidDocument("الفاتورة ليست معتمدة")
        payment.bank_status = decision
        payment.confirmed_by = actor
        payment.confirmed_at = now
        customer = payment.sale.customer
        result = {"decision": decision, "amount": payment.amount}
        if decision == BankStatus.CONFIRMED:
            receipt = _new_receipt(
                customer=customer,
                kind=ReceiptKind.BANK_CONFIRMATION,
                method=ReceiptMethod.BANK,
                amount=payment.amount,
                actor=actor,
                now=now,
                reference=payment.reference,
                received_by=payment.received_by,
                source_type="sale",
                source_id=payment.sale_id,
            )
            entry = ReceivableEntry.objects.filter(
                source_type="sale", source_id=payment.sale_id, kind=EntryKind.SALE
            ).first()
            remaining = payment.amount
            if entry is not None and entry.remaining > 0 and not _is_reversed(entry):
                take = min(entry.remaining, remaining)
                allocation.allocate_to_entry(receipt, entry, take, next_sequence)
                remaining -= take
            if remaining:
                # الفيض رصيد مقدم لا تخصيص على فواتير أخرى (4-T1): سند التأكيد لا يُعكس يدوياً
                # ومستنده فاتورة مؤكدة لا تُعكس، فتخصيصه على فاتورة أخرى يمنع عكسها أبداً.
                # الرصيد يُطبَّق على ما يراه المحصّل مناسباً (`apply_customer_credit`) أو تلقائياً.
                CustomerCredit.objects.create(
                    customer=customer, receipt=receipt, amount=remaining, remaining=remaining
                )
            payment.receipt = receipt
            result["receipt"] = receipt.number
        payment.save(update_fields=["bank_status", "confirmed_by", "confirmed_at", "receipt"])
        _refresh_customer(customer)
        audit(actor, f"bank.{decision}", "sale_payment", payment.id, result)
        return payment.id, result

    return run_idempotent(idempotency_key, "confirm_bank", payload, do)


# ---------- التحصيل ----------


def post_receipt(
    actor: User,
    customer_id,
    amount: int,
    method: str,
    idempotency_key: str,
    *,
    shift_id=None,
    reference: str = "",
    received_by: str = "",
    manual_allocations: list[tuple] | None = None,
    now=None,
) -> PostResult:
    """سند قبض لتحصيل دين قديم. ليس مبيعات. النقدي يدخل درج الوردية المفتوحة."""
    _require_perm(actor, "sale.post", "تحصيل")
    check_amount(amount, name="amount")
    if amount == 0:
        raise InvalidDocument("مبلغ السند صفر")
    if method not in (ReceiptMethod.CASH, ReceiptMethod.BANK):
        # الإعفاء والرصيد والإشعار الدائن لها أوامرها وصلاحياتها؛ ليست وسائل تحصيل (C3)
        raise InvalidDocument("سند التحصيل نقداً أو تحويلاً فقط")
    if method == ReceiptMethod.BANK and not reference.strip():
        raise InvalidDocument("التحويل يحتاج مرجعاً")
    if manual_allocations:
        _require_perm(actor, "receipt.manual_allocation", "تخصيص يدوي")
    now = _now(now)
    payload = {
        "customer_id": str(customer_id),
        "amount": amount,
        "method": method,
        "shift_id": str(shift_id) if shift_id else None,
        "reference": reference,
        "received_by": received_by,
        "manual": [(str(e), a) for e, a in (manual_allocations or [])],
    }

    def do():
        customer = Customer.objects.get(pk=customer_id)
        shift = None
        if method == ReceiptMethod.CASH:
            if not shift_id:
                raise ShiftError("التحصيل النقدي يحتاج وردية مفتوحة")
            shift = _open_shift(shift_id)
        receipt = _new_receipt(
            customer=customer,
            kind=ReceiptKind.COLLECTION,
            method=method,
            amount=amount,
            actor=actor,
            now=now,
            shift=shift,
            reference=reference,
            received_by=received_by,
        )
        remaining = amount
        if manual_allocations:
            for entry_id, alloc_amount in manual_allocations:
                entry = ReceivableEntry.objects.filter(pk=entry_id, customer=customer).first()
                if entry is None:
                    raise InvalidDocument("القيد المطلوب تخصيصه غير موجود لهذا العميل")
                if _is_reversed(entry):
                    raise InvalidDocument("لا تخصيص على قيد معكوس")
                allocation.allocate_to_entry(receipt, entry, alloc_amount, next_sequence)
                remaining -= alloc_amount
            if remaining < 0:
                raise InvalidDocument("التخصيصات تتجاوز مبلغ السند")
        if remaining:
            _, remaining = allocation.allocate_fifo(receipt, remaining, next_sequence)
        credit = None
        if remaining:
            credit = CustomerCredit.objects.create(
                customer=customer, receipt=receipt, amount=remaining, remaining=remaining
            )
        if shift is not None:
            _cash_movement(shift, CashKind.COLLECTION_CASH, amount, "receipt", receipt.id, actor)
        _refresh_customer(customer)
        result = {
            "number": receipt.number,
            "amount": amount,
            "allocated": amount - remaining,
            "credit": remaining,
            "credit_id": str(credit.id) if credit else None,
            "debt_after": customer.receivable_balance,
        }
        audit(actor, "receipt.post", "receipt", receipt.id, result)
        return receipt.id, result

    return run_idempotent(idempotency_key, "post_receipt", payload, do)


# ---------- العكس ----------


def reverse_sale(actor: User, sale_id, reason: str, idempotency_key: str, shift_id=None, now=None):
    """مستند عكسي كامل للفاتورة: المخزون يعود بتكلفته، الدين يُلغى، النقد يُرد في الوردية المفتوحة."""
    _require_perm(actor, "sale.return", "عكس فاتورة")
    if not reason.strip():
        raise InvalidDocument("سبب العكس إلزامي")
    now = _now(now)
    payload = {
        "sale_id": str(sale_id),
        "reason": reason,
        "shift_id": str(shift_id) if shift_id else None,
    }

    def do():
        sale = Sale.objects.select_related("customer").get(pk=sale_id)
        if sale.status != DocumentStatus.POSTED or sale.reversal_of_id is not None:
            raise AlreadyReversed("الفاتورة معكوسة أو ليست معتمدة")
        payments = list(sale.payments.all())
        if any(
            p.method == PaymentMethod.BANK and p.bank_status == BankStatus.CONFIRMED
            for p in payments
        ):
            raise InvalidDocument("فاتورة بتحويل مؤكد تُصحَّح بمرتجع (المرحلة 4) لا بعكس كامل")
        if SalesReturn.objects.filter(sale=sale, status=DocumentStatus.POSTED).exists():
            # العكس الكامل يعيد كل البنود والنقد؛ بعد مرتجع جزئي يضاعفهما (3-N6)
            raise InvalidDocument("فاتورة عليها مرتجع تُصحَّح بمرتجع آخر لا بعكس كامل")
        cash_paid = sum(p.amount for p in payments if p.method == PaymentMethod.CASH)
        shift = None
        if cash_paid:
            if not shift_id:
                raise ShiftError("رد النقد يحتاج وردية مفتوحة")
            shift = _open_shift(shift_id)
        _assert_no_open_count([ln.product for ln in sale.lines.select_related("product")])

        reversal = Sale.objects.create(
            number=next_number("SAL"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            customer=sale.customer,
            shift=shift or sale.shift,
            subtotal=-sale.subtotal,
            discount=-sale.discount,
            total=-sale.total,
            note=sale.note,
            reversal_of=sale,
            reversal_reason=reason,
        )
        for line in sale.lines.all():
            SaleLine.objects.create(
                sale=reversal,
                line_no=line.line_no,
                product=line.product,
                product_unit=line.product_unit,
                qty_milli=-line.qty_milli,
                unit_factor_milli=line.unit_factor_milli,
                base_qty_milli=-line.base_qty_milli,
                unit_price=line.unit_price,
                discount=-line.discount,
                total=-line.total,
                cost_milli=line.cost_milli,
            )
            bal = _balance(line.product)
            new = costing.receive(
                costing.Balance(bal.qty_milli, bal.avg_cost_milli),
                line.base_qty_milli,
                line.cost_milli,
            )
            bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
            bal.save()
            StockMovement.objects.create(
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                product=line.product,
                qty_milli=line.base_qty_milli,
                cost_milli=line.cost_milli,
                kind=MovementKind.SALE_REVERSAL,
                document_type="sale",
                document_id=reversal.id,
                created_by=actor,
            )

        if sale.customer_id:
            entry = ReceivableEntry.objects.get(
                source_type="sale", source_id=sale.id, kind=EntryKind.SALE
            )
            # عكس سندات الدفع مع الفاتورة (نقد) بتخصيص سالب على القيد الأصلي
            for p in payments:
                if p.receipt_id:
                    orig = p.receipt
                    rev = _new_receipt(
                        customer=sale.customer,
                        kind=orig.kind,
                        method=orig.method,
                        amount=-orig.amount,
                        actor=actor,
                        now=now,
                        shift=shift,
                        source_type="sale",
                        source_id=sale.id,
                        reversal_of=orig,
                        reason=reason,
                    )
                    for a in orig.allocations.all():
                        a.entry.remaining += a.amount
                        a.entry.save(update_fields=["remaining"])
                        ReceiptAllocation.objects.create(
                            receipt=rev, entry=a.entry, amount=-a.amount, sequence=next_sequence()
                        )
                    orig.status = DocumentStatus.REVERSED
                    orig.save(update_fields=["status"])
            # سند تطبيق الرصيد المقدم الذي أنشأته الفاتورة نفسها يُعكس معها فيعود الرصيد إلى
            # أرصدته؛ وإلا بقي القيد مطفأً بسند حي وصار دين العميل سالباً (C2)
            for orig in CustomerReceipt.objects.filter(
                source_type="sale",
                source_id=sale.id,
                kind=ReceiptKind.CREDIT_APPLIED,
                status=DocumentStatus.POSTED,
                reversal_of__isnull=True,
            ):
                rev = _new_receipt(
                    customer=sale.customer,
                    kind=orig.kind,
                    method=orig.method,
                    amount=-orig.amount,
                    actor=actor,
                    now=now,
                    source_type="sale",
                    source_id=sale.id,
                    reversal_of=orig,
                    reason=reason,
                )
                for a in orig.allocations.all():
                    a.entry.remaining += a.amount
                    a.entry.save(update_fields=["remaining"])
                    ReceiptAllocation.objects.create(
                        receipt=rev, entry=a.entry, amount=-a.amount, sequence=next_sequence()
                    )
                for use in orig.credit_uses.select_related("credit"):
                    use.credit.remaining += use.amount
                    use.credit.save(update_fields=["remaining"])
                    CustomerCreditUse.objects.create(
                        credit=use.credit, receipt=rev, amount=-use.amount, sequence=next_sequence()
                    )
                orig.status = DocumentStatus.REVERSED
                orig.save(update_fields=["status"])
            # سند لاحق ما زال حياً على القيد يمنع العكس؛ سند عُكس (تخصيصاه موجب وسالب) لا يمنعه،
            # وسند الرصيد الذي أنشأته الفاتورة نفسها (وعكسه) خارج الحساب (4-S2)
            own = Q(receipt__source_type="sale", receipt__source_id=sale.id) | Q(
                receipt__reversal_of__source_type="sale", receipt__reversal_of__source_id=sale.id
            )
            foreign = entry.allocations.exclude(own).aggregate(s=Sum("amount"))["s"] or 0
            if foreign != 0:
                raise InvalidDocument("الفاتورة سُدِّد جزء منها بسند تحصيل لاحق؛ اعكس السند أولاً")
            ReceivableEntry.objects.create(
                customer=sale.customer,
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                kind=EntryKind.SALE_REVERSAL,
                amount=-sale.total,
                remaining=-sale.total,
                due_date=entry.due_date,
                source_type="sale",
                source_id=reversal.id,
                reversal_of=entry,
            )
        for p in payments:
            if p.method == PaymentMethod.BANK and p.bank_status == BankStatus.PENDING:
                p.bank_status = BankStatus.REJECTED
                p.confirmed_by, p.confirmed_at = actor, now
                p.save(update_fields=["bank_status", "confirmed_by", "confirmed_at"])
        if cash_paid:
            _cash_movement(shift, CashKind.REFUND, -cash_paid, "sale", reversal.id, actor)

        sale.status = DocumentStatus.REVERSED
        sale.save(update_fields=["status"])
        if sale.customer_id:
            _refresh_customer(sale.customer)
        result = {"number": reversal.number, "reverses": sale.number, "refund_cash": cash_paid}
        audit(actor, "sale.reverse", "sale", sale.id, {**result, "reason": reason})
        return reversal.id, result

    return run_idempotent(idempotency_key, "reverse_sale", payload, do)


def reverse_receipt(
    actor: User, receipt_id, reason: str, idempotency_key: str, shift_id=None, now=None
):
    """سند عكسي لسند تحصيل (مثلاً سُجِّل على عميل خاطئ). لا محو."""
    _require_perm(actor, "sale.return", "عكس سند")
    if not reason.strip():
        raise InvalidDocument("سبب العكس إلزامي")
    now = _now(now)
    payload = {
        "receipt_id": str(receipt_id),
        "reason": reason,
        "shift_id": str(shift_id) if shift_id else None,
    }

    def do():
        orig = CustomerReceipt.objects.select_related("customer").get(pk=receipt_id)
        if orig.status != DocumentStatus.POSTED or orig.reversal_of_id is not None:
            raise AlreadyReversed("السند معكوس أو ليس معتمداً")
        if orig.kind not in (
            ReceiptKind.COLLECTION,
            ReceiptKind.CREDIT_APPLIED,
            ReceiptKind.WRITE_OFF,
        ):
            raise InvalidDocument("هذا النوع من السندات يُعكس بعكس مستنده الأصلي")
        if orig.kind == ReceiptKind.WRITE_OFF:
            _require_perm(actor, "debt.waive", "عكس إعفاء")
        for credit in orig.credits.all():
            if credit.remaining != credit.amount:
                raise InvalidDocument("استُهلك جزء من الرصيد المقدم لهذا السند؛ لا يُعكس")
        shift = None
        if orig.method == ReceiptMethod.CASH:
            if not shift_id:
                raise ShiftError("رد النقد يحتاج وردية مفتوحة")
            shift = _open_shift(shift_id)
        rev = _new_receipt(
            customer=orig.customer,
            kind=orig.kind,
            method=orig.method,
            amount=-orig.amount,
            actor=actor,
            now=now,
            shift=shift,
            reference=orig.reference,
            reversal_of=orig,
            reason=reason,
        )
        for a in orig.allocations.all():
            a.entry.remaining += a.amount
            a.entry.save(update_fields=["remaining"])
            ReceiptAllocation.objects.create(
                receipt=rev, entry=a.entry, amount=-a.amount, sequence=next_sequence()
            )
        for credit in orig.credits.all():
            credit.remaining = 0
            credit.save(update_fields=["remaining"])
        # سند تطبيق رصيد: إعادة ما استُهلك إلى أرصدته
        for use in orig.credit_uses.select_related("credit"):
            use.credit.remaining += use.amount
            use.credit.save(update_fields=["remaining"])
            CustomerCreditUse.objects.create(
                credit=use.credit, receipt=rev, amount=-use.amount, sequence=next_sequence()
            )
        if shift is not None:
            _cash_movement(shift, CashKind.REFUND, -orig.amount, "receipt", rev.id, actor)
        orig.status = DocumentStatus.REVERSED
        orig.save(update_fields=["status"])
        _refresh_customer(orig.customer)
        result = {"number": rev.number, "reverses": orig.number, "amount": orig.amount}
        audit(actor, "receipt.reverse", "receipt", orig.id, {**result, "reason": reason})
        return rev.id, result

    return run_idempotent(idempotency_key, "reverse_receipt", payload, do)


# ---------- المشتريات والموردون (المرحلة 3، نقطة 3أ) ----------


def _refresh_supplier(supplier: Supplier) -> None:
    supplier.payable_balance = payables.outstanding(supplier.id)
    supplier.save(update_fields=["payable_balance"])


def post_purchase(actor: User, purchase_id, idempotency_key: str, now=None) -> PostResult:
    """اعتماد فاتورة شراء مسودة: استلام المخزون بتكلفة وحدة الشراء ومعاملها، وقيد مستحق للمورد."""
    _require_perm(actor, "purchase.manage", "اعتماد شراء")
    now = _now(now)
    payload = {"purchase_id": str(purchase_id)}

    def do():
        purchase = Purchase.objects.select_related("supplier").get(pk=purchase_id)
        if purchase.status != DocumentStatus.DRAFT:
            raise InvalidDocument("الفاتورة ليست مسودة")
        if purchase.supplier.is_archived:
            raise InvalidDocument("المورد مؤرشف")
        lines = list(purchase.lines.select_related("product", "product_unit"))
        if not lines:
            raise InvalidDocument("الفاتورة بلا بنود")
        _assert_no_open_count([line.product for line in lines])
        total = 0
        for line in lines:
            check_milli(line.qty_milli)
            check_amount(line.unit_cost, name="unit_cost")
            factor = line.product_unit.factor_milli if line.product_unit_id else MILLI
            base_qty = line.qty_milli * factor // MILLI
            cost_milli = costing.purchase_unit_cost_milli(line.unit_cost, factor)
            line.unit_factor_milli = factor
            line.total = line_total(line.qty_milli, line.unit_cost)
            line.save(update_fields=["unit_factor_milli", "total"])
            total += line.total
            bal = _balance(line.product)
            new = costing.receive(
                costing.Balance(bal.qty_milli, bal.avg_cost_milli), base_qty, cost_milli
            )
            bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
            bal.save()
            StockMovement.objects.create(
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                product=line.product,
                qty_milli=base_qty,
                cost_milli=cost_milli,
                kind=MovementKind.PURCHASE,
                document_type="purchase",
                document_id=purchase.id,
                created_by=actor,
            )
        purchase.number = next_number("PUR")
        purchase.status = DocumentStatus.POSTED
        purchase.sequence = next_sequence()
        purchase.run_id = runtime.RUN_ID
        purchase.posted_by = actor
        purchase.posted_at = now
        purchase.total = total
        purchase.idempotency_key = idempotency_key
        purchase.save()
        payables.add_entry(
            purchase.supplier,
            "purchase",
            total,
            purchase.invoice_date,
            "purchase",
            purchase.id,
            next_sequence(),
        )
        _refresh_supplier(purchase.supplier)
        result = {
            "number": purchase.number,
            "total": total,
            "payable": purchase.supplier.payable_balance,
        }
        audit(actor, "purchase.post", "purchase", purchase.id, result)
        return purchase.id, result

    return run_idempotent(idempotency_key, "post_purchase", payload, do)


def purchase_line_base_qty(pl: PurchaseLine) -> int:
    """إجمالي بند الشراء بالوحدة الأساسية: كرتونة 12 ← 12,000؛ شوال 2.5 كجم ← 2,500."""
    return pl.qty_milli * pl.unit_factor_milli // MILLI


def purchase_returned(pl: PurchaseLine) -> tuple[int, int, int]:
    """ما رُدّ من البند في مرتجعات معتمدة: (بالوحدة الأساسية، بوحدة الشراء كما عُرض، وما قُيِّد
    للمورد عنه بالجنيه)."""
    agg = PurchaseReturnLine.objects.filter(
        purchase_line=pl, purchase_return__status=DocumentStatus.POSTED
    ).aggregate(b=Sum("base_qty_milli"), q=Sum("qty_milli"), a=Sum("amount"))
    return agg["b"] or 0, agg["q"] or 0, agg["a"] or 0


def purchase_return_amount(
    pl: PurchaseLine, already_base: int, base_qty: int, credited: int | None = None
) -> int:
    """قيمة مرتجع شراء تراكمية من إجمالي بند الشراء بالوحدة الأساسية: قيمة كل ما رُدّ حتى الآن
    ناقص **ما قُيِّد للمورد فعلاً** عن المرتجعات السابقة، فمجموع المرتجعات المتتالية يساوي إجمالي
    البند بالضبط ولا يصير المورد مديناً (3-T2، كما في مرتجع البيع 3-N3) ولو حُسب السابق بمقياس
    آخر (مرتجعات قبل الترحيل بوحدة الشراء، 3-V1). لا تقل عن صفر: المرتجع لا يُدين المورد.
    """
    total = pl.total or line_total(pl.qty_milli, pl.unit_cost)
    full = purchase_line_base_qty(pl)

    def cumulative(q: int) -> int:
        return round_to_pound(Decimal(total) * q / full)

    before = cumulative(already_base) if credited is None else credited
    return max(cumulative(already_base + base_qty) - before, 0)


def plan_purchase_return(lines) -> dict:
    """بنود مرتجع شراء بكمياتها الأساسية كما يفحصها الاعتماد (والمسودة تعرض بها):
    {معرّف بند الشراء: (البند، ما رُدّ قبلُ بالأساسية، [(بند المرتجع، كميته الأساسية، كميته
    المعروضة بوحدة الشراء)]، مجموع الأساسية، قيمة المرتجع لهذا البند بالجنيه)}.

    - `base_qty_milli` (عبوة واحدة من كرتونة، 3-U2 كما في مرتجع البيع D-124) يُؤخذ كما هو، وما كُتب
      معه بوحدة الشراء يُهمل ويُشتق للعرض (3-V3).
    - `qty_milli` بوحدة الشراء يُحوَّل بالمعامل مقرَّباً لأسفل؛ ومن يرد كل ما بقي بوحدة الشراء
      (وحدها، بلا كمية أساسية معها على البند نفسه) يرد كل ما بقي بالأساسية، فلا تبقى بقية غرام
      لموزون معامله ليس من مضاعفات 1000 (3-U3) مهما كبر فرق تقريب العرض (3-W2)؛ ومع كمية أساسية
      على البند نفسه لا تعديل، فالزائد عن المتبقي يُرفض ولا يُقصّ (3-V2).
    - البند المكرر في المرتجع يُجمع قبل مقارنته بالمتبقي (3-N2)؛ المتبقي والعبوة الكاملة بالأساسية.
    - الكميات المعروضة بوحدة الشراء لا تتجاوز المشترى، وتبلغه حين يُستنفد البند (3-V3).
    """
    groups: dict = {}
    for rl in lines:
        groups.setdefault(rl.purchase_line_id, (rl.purchase_line, []))[1].append(rl)
    plan: dict = {}
    for pl_id, (pl, items) in groups.items():
        name = pl.product.name_ar
        factor = pl.unit_factor_milli
        already_base, already_pu, credited = purchase_returned(pl)
        full = purchase_line_base_qty(pl)
        left = full - already_base
        bases: list = []
        pu_total, direct, last_pu = 0, 0, None
        for rl in items:
            if rl.base_qty_milli is not None:
                if rl.base_qty_milli <= 0:
                    raise InvalidDocument(f"{name}: كمية المرتجع صفر")
                bases.append([rl, rl.base_qty_milli, None])
                direct += rl.base_qty_milli
            else:
                if rl.qty_milli <= 0:
                    raise InvalidDocument(f"{name}: كمية المرتجع صفر")
                bases.append([rl, rl.qty_milli * factor // MILLI, rl.qty_milli])
                pu_total += rl.qty_milli
                last_pu = bases[-1]
        if pu_total:
            if already_pu + pu_total > pl.qty_milli:
                raise InvalidDocument(
                    f"{name}: كمية المرتجع تتجاوز المتبقي القابل للرد", available=left
                )
            if already_pu + pu_total == pl.qty_milli and not direct:  # كل ما بقي بوحدة الشراء
                # «كل ما بقي» يعني كل ما بقي بالأساسية مهما كبر فرق تقريب العرض (3-W2)؛ مع كمية
                # أساسية على البند نفسه لا تعديل، فالزائد يُرفض أدناه لا يُقصّ (3-V2)
                last_pu[1] += left - sum(b for _, b, _q in bases)
        total_base = sum(b for _, b, _q in bases)
        if total_base <= 0 or total_base > left or any(b <= 0 for _, b, _q in bases):
            raise InvalidDocument(
                f"{name}: كمية المرتجع تتجاوز المتبقي القابل للرد", available=left
            )
        if not pl.product.is_weighed and any(b % MILLI for _, b, _q in bases):  # جزء عبوة (3-T3)
            raise InvalidDocument(f"{name}: كمية صحيحة فقط")
        # العرض بوحدة الشراء: المشتق للمُدخَل بالأساسية، ومجموع المرتجع لا يتجاوز ما بقي بوحدة
        # الشراء ويبلغه إن استُنفد البند
        remaining_pu = pl.qty_milli - already_pu
        for entry in bases:
            if entry[2] is None:
                entry[2] = entry[1] * MILLI // factor  # مقرَّب لأسفل كما في D-142
        shown = sum(q for _, _b, q in bases)
        if shown > remaining_pu:  # يُقصّ من الأخير فما قبله حتى لا يتجاوز المشترى (3-W3)
            excess = shown - remaining_pu
            for entry in reversed(bases):
                cut = min(entry[2], excess)
                entry[2] -= cut
                excess -= cut
                if not excess:
                    break
        elif already_base + total_base == full:  # الاستنفاد يبلغ المشترى بالضبط
            bases[-1][2] += remaining_pu - shown
        amount = purchase_return_amount(pl, already_base, total_base, credited)
        plan[pl_id] = (pl, already_base, bases, total_base, amount)
    return plan


def post_purchase_return(actor: User, return_id, idempotency_key: str, now=None) -> PostResult:
    """اعتماد مرتجع شراء: الكمية تخرج بتكلفة استلامها، وقيد سالب على المورد."""
    _require_perm(actor, "purchase.manage", "اعتماد مرتجع شراء")
    now = _now(now)
    payload = {"return_id": str(return_id)}

    def do():
        ret = PurchaseReturn.objects.select_related("purchase__supplier").get(pk=return_id)
        if ret.status != DocumentStatus.DRAFT:
            raise InvalidDocument("المرتجع ليس مسودة")
        purchase = ret.purchase
        if purchase.status != DocumentStatus.POSTED:
            raise InvalidDocument("المرتجع من فاتورة شراء معتمدة فقط")
        lines = list(
            ret.lines.select_related("purchase_line__product", "purchase_line__product_unit")
        )
        if not lines:
            raise InvalidDocument("المرتجع بلا بنود")
        _assert_no_open_count([rl.purchase_line.product for rl in lines])
        # الكميات كلها بالوحدة الأساسية (3-U2/3-U3)؛ البند المكرر مجموعٌ قبل مقارنته بالمتبقي (3-N2)
        plan = plan_purchase_return(lines)
        total = 0
        for pl, _already_base, bases, _base_sum, amount in plan.values():
            total += amount  # قيمة البند مرة واحدة لمجموع كمياته في هذا المرتجع
            factor = pl.unit_factor_milli
            cost_milli = costing.purchase_unit_cost_milli(pl.unit_cost, factor)
            bal = _balance(pl.product)
            for i, (rl, base_qty, qty_shown) in enumerate(bases):
                try:
                    new = costing.remove_at_cost(
                        costing.Balance(bal.qty_milli, bal.avg_cost_milli), base_qty, cost_milli
                    )
                except costing.InsufficientStockError as exc:
                    raise InsufficientStock(
                        f"الكمية غير متوفرة للرد: {pl.product.name_ar}",
                        product_id=str(pl.product_id),
                        available=exc.available,
                        requested=exc.requested,
                    ) from exc
                bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
                bal.save()
                StockMovement.objects.create(
                    sequence=next_sequence(),
                    run_id=runtime.RUN_ID,
                    product=pl.product,
                    qty_milli=-base_qty,
                    cost_milli=cost_milli,
                    kind=MovementKind.PURCHASE_RETURN,
                    document_type="purchase_return",
                    document_id=ret.id,
                    created_by=actor,
                )
                # ما اعتُمد يُحفظ بالأساسية (منه يُحسب المتبقي لاحقاً) وبوحدة الشراء للعرض، وما
                # قُيِّد للمورد عن البند على أول سطر له (منه يُحسب التالي تراكمياً، 3-V1)
                rl.base_qty_milli, rl.qty_milli = base_qty, qty_shown
                rl.amount = amount if i == 0 else 0
                rl.save(update_fields=["base_qty_milli", "qty_milli", "amount"])
        ret.number = next_number("PRT")
        ret.status = DocumentStatus.POSTED
        ret.sequence = next_sequence()
        ret.run_id = runtime.RUN_ID
        ret.posted_by = actor
        ret.posted_at = now
        ret.total = total
        ret.idempotency_key = idempotency_key
        ret.save()
        payables.add_entry(
            purchase.supplier,
            "purchase_return",
            -total,
            now.date(),
            "purchase_return",
            ret.id,
            next_sequence(),
        )
        _refresh_supplier(purchase.supplier)
        result = {
            "number": ret.number,
            "total": total,
            "payable": purchase.supplier.payable_balance,
        }
        audit(actor, "purchase_return.post", "purchase_return", ret.id, result)
        return ret.id, result

    return run_idempotent(idempotency_key, "post_purchase_return", payload, do)


def post_supplier_payment(
    actor: User, payment_id, idempotency_key: str, shift_id=None, now=None
) -> PostResult:
    """دفعة لمورد: نقدية من درج الوردية المفتوحة أو تحويل؛ تُخصَّص على الأقدم استحقاقاً.

    لا تتجاوز المستحق في 3أ (الدفع المقدم للمورد في مرحلة لاحقة).
    """
    _require_perm(actor, "purchase.manage", "دفعة لمورد")
    now = _now(now)
    payload = {"payment_id": str(payment_id), "shift_id": str(shift_id) if shift_id else None}

    def do():
        payment = SupplierPayment.objects.select_related("supplier").get(pk=payment_id)
        if payment.status != DocumentStatus.DRAFT:
            raise InvalidDocument("الدفعة ليست مسودة")
        check_amount(payment.amount, name="amount")
        if payment.amount == 0:
            raise InvalidDocument("مبلغ الدفعة صفر")
        if payment.method == "bank" and not payment.reference.strip():
            raise InvalidDocument("التحويل يحتاج مرجعاً")
        outstanding = payables.outstanding(payment.supplier_id)
        if payment.amount > outstanding:
            raise InvalidDocument(
                "الدفعة تتجاوز المستحق للمورد", outstanding=outstanding, amount=payment.amount
            )
        shift = None
        if payment.method == "cash":
            if not shift_id:
                raise ShiftError("الدفع النقدي يحتاج وردية مفتوحة")
            shift = _open_shift(shift_id)
        payment.number = next_number("SPY")
        payment.status = DocumentStatus.POSTED
        payment.sequence = next_sequence()
        payment.run_id = runtime.RUN_ID
        payment.posted_by = actor
        payment.posted_at = now
        payment.idempotency_key = idempotency_key
        payment.save()
        allocated = payables.allocate_fifo(
            payment.supplier_id, payment.id, payment.amount, next_sequence
        )
        if allocated != payment.amount:
            raise InvalidDocument("تعذر تخصيص كامل الدفعة")
        if shift is not None:
            _cash_movement(
                shift,
                CashKind.SUPPLIER_PAYMENT,
                -payment.amount,
                "supplier_payment",
                payment.id,
                actor,
            )
        _refresh_supplier(payment.supplier)
        result = {
            "number": payment.number,
            "amount": payment.amount,
            "payable": payment.supplier.payable_balance,
        }
        audit(actor, "supplier_payment.post", "supplier_payment", payment.id, result)
        return payment.id, result

    return run_idempotent(idempotency_key, "post_supplier_payment", payload, do)


# ---------- التسويات والجرد ----------


def _apply_adjustment(adjustment: Adjustment, actor: User, now, kind: str) -> None:
    """تطبيق تسوية على الرصيد: الزيادة بالمتوسط الحالي، والنقص بالمتوسط دون سالب."""
    bal = _balance(adjustment.product)
    current = costing.Balance(bal.qty_milli, bal.avg_cost_milli)
    if adjustment.qty_milli > 0:
        new = costing.receive(current, adjustment.qty_milli, current.avg_cost_milli)
        cost = current.avg_cost_milli
    else:
        try:
            new, cost = costing.issue(current, -adjustment.qty_milli)
        except costing.InsufficientStockError as exc:
            raise InsufficientStock(
                f"الكمية غير متوفرة للتسوية: {adjustment.product.name_ar}",
                product_id=str(adjustment.product_id),
                available=exc.available,
                requested=exc.requested,
            ) from exc
    bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
    bal.save()
    StockMovement.objects.create(
        sequence=next_sequence(),
        run_id=runtime.RUN_ID,
        product=adjustment.product,
        qty_milli=adjustment.qty_milli,
        cost_milli=cost,
        kind=kind,
        document_type="adjustment",
        document_id=adjustment.id,
        created_by=actor,
    )
    adjustment.cost_milli = cost


def post_adjustment(actor: User, adjustment_id, idempotency_key: str, now=None) -> PostResult:
    _require_perm(actor, "inventory.count", "اعتماد تسوية")
    now = _now(now)
    payload = {"adjustment_id": str(adjustment_id)}

    def do():
        adj = Adjustment.objects.select_related("product").get(pk=adjustment_id)
        if adj.status != "draft":
            raise InvalidDocument("التسوية ليست مسودة")
        if adj.qty_milli == 0:
            raise InvalidDocument("كمية التسوية صفر")
        _assert_no_open_count([adj.product])
        _apply_adjustment(adj, actor, now, MovementKind.ADJUSTMENT)
        adj.number = next_number("ADJ")
        adj.status = "posted"
        adj.sequence = next_sequence()
        adj.posted_by = actor
        adj.posted_at = now
        adj.idempotency_key = idempotency_key
        adj.save()
        result = {"number": adj.number, "qty_milli": adj.qty_milli, "reason": adj.reason}
        audit(actor, "adjustment.post", "adjustment", adj.id, result)
        return adj.id, result

    return run_idempotent(idempotency_key, "post_adjustment", payload, do)


def reverse_adjustment(actor: User, adjustment_id, reason: str, idempotency_key: str, now=None):
    """تسوية عكسية بنفس الكمية معكوسة الإشارة وبنفس التكلفة المسجَّلة."""
    _require_perm(actor, "inventory.count", "عكس تسوية")
    if not reason.strip():
        raise InvalidDocument("سبب العكس إلزامي")
    now = _now(now)
    payload = {"adjustment_id": str(adjustment_id), "reason": reason}

    def do():
        orig = Adjustment.objects.select_related("product").get(pk=adjustment_id)
        if orig.status != "posted":
            raise AlreadyReversed("التسوية معكوسة أو غير معتمدة")
        _assert_no_open_count([orig.product])
        rev = Adjustment.objects.create(
            product=orig.product,
            qty_milli=-orig.qty_milli,
            reason=orig.reason,
            note=f"عكس {orig.number}: {reason}"[:200],
            created_by=actor,
        )
        bal = _balance(orig.product)
        current = costing.Balance(bal.qty_milli, bal.avg_cost_milli)
        if rev.qty_milli > 0:
            new = costing.receive(current, rev.qty_milli, orig.cost_milli or current.avg_cost_milli)
        else:
            try:
                new = costing.remove_at_cost(current, -rev.qty_milli, orig.cost_milli or 0)
            except costing.InsufficientStockError as exc:
                raise InsufficientStock(
                    f"الكمية غير متوفرة للعكس: {orig.product.name_ar}",
                    product_id=str(orig.product_id),
                    available=exc.available,
                    requested=exc.requested,
                ) from exc
        bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
        bal.save()
        StockMovement.objects.create(
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            product=orig.product,
            qty_milli=rev.qty_milli,
            cost_milli=orig.cost_milli or 0,
            kind=MovementKind.ADJUSTMENT_REVERSAL,
            document_type="adjustment",
            document_id=rev.id,
            created_by=actor,
        )
        rev.number = next_number("ADJ")
        rev.status = "posted"
        rev.sequence = next_sequence()
        rev.posted_by = actor
        rev.posted_at = now
        rev.cost_milli = orig.cost_milli
        rev.idempotency_key = idempotency_key
        rev.save()
        orig.status = "reversed"
        orig.save(update_fields=["status"])
        result = {"number": rev.number, "reverses": orig.number}
        audit(actor, "adjustment.reverse", "adjustment", orig.id, {**result, "reason": reason})
        return rev.id, result

    return run_idempotent(idempotency_key, "reverse_adjustment", payload, do)


def post_inventory_count(actor: User, count_id, idempotency_key: str, now=None) -> PostResult:
    """اعتماد جلسة جرد: كل بند معدود بفرق يصبح تسوية معتمدة بسببه؛ غير المعدود لا يتغير."""
    _require_perm(actor, "inventory.count", "اعتماد جرد")
    now = _now(now)
    payload = {"count_id": str(count_id)}

    def do():
        count = InventoryCount.objects.get(pk=count_id)
        if count.status != "draft":
            raise InvalidDocument("الجلسة ليست مفتوحة")
        lines = list(count.lines.select_related("product").filter(counted_qty_milli__isnull=False))
        if not lines:
            raise InvalidDocument("لا بنود معدودة في الجلسة")
        created = []
        for line in lines:
            bal = _balance(line.product)
            # الفرق يُحسب على الرصيد الحالي لا لقطة البدء: ما بيع أثناء الجلسة ممنوع أصلاً
            diff = line.counted_qty_milli - bal.qty_milli
            if diff == 0:
                continue
            adj = Adjustment.objects.create(
                product=line.product,
                qty_milli=diff,
                reason=line.reason or AdjustmentReason.COUNT,
                note=line.note or f"جرد {count.id}",
                count_line=line,
                created_by=actor,
            )
            _apply_adjustment(adj, actor, now, MovementKind.ADJUSTMENT)
            adj.number = next_number("ADJ")
            adj.status = "posted"
            adj.sequence = next_sequence()
            adj.posted_by = actor
            adj.posted_at = now
            adj.idempotency_key = f"{idempotency_key}:{line.id}"
            adj.save()
            created.append(
                {"product": line.product.name_ar, "diff_milli": diff, "number": adj.number}
            )
        count.number = next_number("CNT")
        count.status = "posted"
        count.posted_by = actor
        count.posted_at = now
        count.idempotency_key = idempotency_key
        count.save()
        result = {"number": count.number, "adjustments": created, "counted": len(lines)}
        audit(actor, "inventory.count.post", "inventory_count", count.id, result)
        return count.id, result

    return run_idempotent(idempotency_key, "post_inventory_count", payload, do)


# ---------- المرحلة 4أ: الرصيد المقدم، الإعفاء، الأرصدة الافتتاحية، المرتجعات ----------


def apply_customer_credit(
    actor: User,
    customer_id,
    idempotency_key: str,
    *,
    amount: int | None = None,
    manual_allocations: list[tuple] | None = None,
    now=None,
) -> PostResult:
    """يسدّد ديون العميل من رصيده المقدم (سند `credit_applied`). لا نقد ولا درج."""
    _require_perm(actor, "credit.apply", "تطبيق رصيد مقدم")
    if manual_allocations:
        _require_perm(actor, "receipt.manual_allocation", "تخصيص يدوي")
    now = _now(now)
    payload = {
        "customer_id": str(customer_id),
        "amount": amount,
        "manual": [(str(e), a) for e, a in (manual_allocations or [])],
    }

    def do():
        customer = Customer.objects.get(pk=customer_id)
        avail = credit_ledger.available(customer.id)
        debt = compute_position(customer.id).receivable
        wanted = amount if amount is not None else min(avail, max(debt, 0))
        check_amount(wanted, name="amount")
        if wanted == 0:
            raise InvalidDocument("لا رصيد مقدم أو لا دين لتطبيقه عليه", available=avail, debt=debt)
        if wanted > avail:
            raise InvalidDocument("المبلغ يتجاوز الرصيد المقدم", available=avail)
        receipt = _new_receipt(
            customer=customer,
            kind=ReceiptKind.CREDIT_APPLIED,
            method=ReceiptMethod.CREDIT,
            amount=wanted,
            actor=actor,
            now=now,
        )
        used = credit_ledger.consume(customer.id, receipt, wanted, next_sequence)
        remaining = used
        if manual_allocations:
            for entry_id, alloc_amount in manual_allocations:
                entry = ReceivableEntry.objects.filter(pk=entry_id, customer=customer).first()
                if entry is None:
                    raise InvalidDocument("القيد المطلوب تخصيصه غير موجود لهذا العميل")
                if _is_reversed(entry):
                    raise InvalidDocument("لا تخصيص على قيد معكوس")
                allocation.allocate_to_entry(receipt, entry, alloc_amount, next_sequence)
                remaining -= alloc_amount
            if remaining < 0:
                raise InvalidDocument("التخصيصات تتجاوز المبلغ")
        if remaining:
            _, remaining = allocation.allocate_fifo(receipt, remaining, next_sequence)
        if remaining:
            raise InvalidDocument("المبلغ أكبر من الدين المفتوح", unallocated=remaining)
        _refresh_customer(customer)
        result = {
            "number": receipt.number,
            "applied": used,
            "debt_after": customer.receivable_balance,
            "credit_after": customer.credit_balance,
        }
        audit(actor, "credit.apply", "receipt", receipt.id, result)
        return receipt.id, result

    return run_idempotent(idempotency_key, "apply_credit", payload, do)


def waive_debt(
    actor: User,
    customer_id,
    amount: int,
    reason: str,
    idempotency_key: str,
    *,
    manual_allocations: list[tuple] | None = None,
    now=None,
) -> PostResult:
    """إعفاء من دين: صلاحية مالك غير قابلة للتفويض، سبب إلزامي، لا يدخل الدرج ولا يُعدّ تحصيلاً."""
    _require_perm(actor, "debt.waive", "إعفاء من دين")
    check_amount(amount, name="amount")
    if amount == 0:
        raise InvalidDocument("مبلغ الإعفاء صفر")
    if not reason.strip():
        raise InvalidDocument("سبب الإعفاء إلزامي")
    now = _now(now)
    payload = {
        "customer_id": str(customer_id),
        "amount": amount,
        "reason": reason,
        "manual": [(str(e), a) for e, a in (manual_allocations or [])],
    }

    def do():
        customer = Customer.objects.get(pk=customer_id)
        receipt = _new_receipt(
            customer=customer,
            kind=ReceiptKind.WRITE_OFF,
            method=ReceiptMethod.WAIVER,
            amount=amount,
            actor=actor,
            now=now,
            reason=reason,
        )
        remaining = amount
        for entry_id, alloc_amount in manual_allocations or []:
            entry = ReceivableEntry.objects.filter(pk=entry_id, customer=customer).first()
            if entry is None:
                raise InvalidDocument("القيد المطلوب تخصيصه غير موجود لهذا العميل")
            if _is_reversed(entry):  # وإلا أُطفئ قيد يصفّيه عكسه فصار الدين سالباً (4-S1)
                raise InvalidDocument("لا تخصيص على قيد معكوس")
            allocation.allocate_to_entry(receipt, entry, alloc_amount, next_sequence)
            remaining -= alloc_amount
        if remaining < 0:
            raise InvalidDocument("التخصيصات تتجاوز مبلغ الإعفاء")
        if remaining:
            _, remaining = allocation.allocate_fifo(receipt, remaining, next_sequence)
        if remaining:
            raise InvalidDocument("الإعفاء أكبر من الدين المفتوح", unallocated=remaining)
        _refresh_customer(customer)
        result = {
            "number": receipt.number,
            "amount": amount,
            "reason": reason,
            "debt_after": customer.receivable_balance,
        }
        audit(actor, "debt.waive", "receipt", receipt.id, result)
        return receipt.id, result

    return run_idempotent(idempotency_key, "waive_debt", payload, do)


def post_opening_balance(
    actor: User,
    idempotency_key: str,
    *,
    customer_id=None,
    supplier_id=None,
    amount: int,
    as_of: dt.date,
    due_date: dt.date | None = None,
    note: str = "",
    now=None,
) -> PostResult:
    """رصيد سابق من الدفتر الورقي: قيد مستحق فقط، لا مبيعات ولا مخزون. موافقة المالك."""
    _require_perm(actor, "opening_balance.post", "رصيد افتتاحي")
    check_amount(amount, name="amount")
    if amount == 0:
        raise InvalidDocument("المبلغ صفر")
    if bool(customer_id) == bool(supplier_id):
        raise InvalidDocument("حدد عميلاً أو مورداً (واحداً فقط)")
    now = _now(now)
    payload = {
        "note": note,  # ملاحظة مختلفة بنفس المفتاح = محتوى مختلف (L2)
        "customer_id": str(customer_id) if customer_id else None,
        "supplier_id": str(supplier_id) if supplier_id else None,
        "amount": amount,
        "as_of": as_of.isoformat(),
        "due_date": due_date.isoformat() if due_date else None,
    }

    def do():
        customer = Customer.objects.get(pk=customer_id) if customer_id else None
        supplier = Supplier.objects.get(pk=supplier_id) if supplier_id else None
        doc = OpeningBalance.objects.create(
            number=next_number("OPN"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            customer=customer,
            supplier=supplier,
            amount=amount,
            as_of=as_of,
            due_date=due_date,
            note=note[:300],
        )
        if customer is not None:
            ReceivableEntry.objects.create(
                customer=customer,
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                kind=EntryKind.OPENING_BALANCE,
                amount=amount,
                remaining=amount,
                due_date=due_date or as_of,
                source_type="opening_balance",
                source_id=doc.id,
            )
            _refresh_customer(customer)
            after = customer.receivable_balance
        else:
            payables.add_entry(
                supplier,
                "opening_balance",
                amount,
                due_date or as_of,
                "opening_balance",
                doc.id,
                next_sequence(),
            )
            _refresh_supplier(supplier)
            after = supplier.payable_balance
        result = {"number": doc.number, "amount": amount, "balance_after": after}
        audit(actor, "opening_balance.post", "opening_balance", doc.id, result)
        return doc.id, result

    return run_idempotent(idempotency_key, "opening_balance", payload, do)


@dataclass(frozen=True)
class ReturnLineInput:
    sale_line_id: str
    qty_milli: int | None = None  # بوحدة البيع الأصلية
    base_qty_milli: int | None = None  # أو بالوحدة الأساسية (عبوة من كرتونة)؛ أحدهما لا كلاهما


@dataclass(frozen=True)
class ReturnInput:
    sale_id: str
    lines: list[ReturnLineInput]
    reason: str
    reduce_debt: int = 0  # حتى المتبقي غير المسدَّد من قيد الفاتورة
    cash_refund: int = 0  # للجزء المسدَّد فقط؛ يحتاج وردية مفتوحة
    customer_credit: int = 0  # للجزء المسدَّد: رصيد مقدم
    shift_id: str | None = None

    def payload(self) -> dict:
        return {
            "sale_id": self.sale_id,
            "lines": [ln.__dict__ for ln in self.lines],
            "reason": self.reason,
            "reduce_debt": self.reduce_debt,
            "cash_refund": self.cash_refund,
            "customer_credit": self.customer_credit,
            "shift_id": self.shift_id,
        }


def _line_net_shares(sale: Sale, lines: list[SaleLine]) -> dict:
    """صافي كل بند بعد توزيع خصم الفاتورة بنسبة قيمته (أكبر البواقي)؛ مجموع الحصص = إجمالي الفاتورة.

    قيمة المرتجع من هذه الحصة لا من صافي البند وحده، وإلا رُدّ عن المخصوم أكثر مما دُفع (3-R1).
    """
    subtotal = sum(ln.total for ln in lines)
    if not sale.discount or subtotal <= 0:
        return {ln.id: ln.total for ln in lines}
    target = subtotal - sale.discount
    exact = {ln.id: Decimal(ln.total) * target / subtotal for ln in lines}
    shares = {k: int(v) for k, v in exact.items()}
    remainder = target - sum(shares.values())
    by_remainder = sorted(
        lines, key=lambda ln: (exact[ln.id] - shares[ln.id], -ln.line_no), reverse=True
    )
    for ln in by_remainder[:remainder]:
        shares[ln.id] += 1
    return shares


def _prepare_return_lines(sale: Sale, items: list[ReturnLineInput]) -> list[tuple]:
    """بنود المرتجع جاهزة للاعتماد أو للعرض: [(بند البيع، الكمية بوحدة البيع، بالأساسية، القيمة)].

    - البند المكرر في الطلب يُدمج وتُجمع كمياته قبل مقارنتها بالمتبقي (3-N2).
    - الكمية بوحدة البيع أو بالوحدة الأساسية (عبوة من كرتونة)؛ المتبقي والقيمة بالأساسية دائماً.
    - القيمة تراكمية من حصة البند بعد خصم الفاتورة: قيمة كل ما رُدّ حتى الآن ناقص ما سبق رده،
      فمجموع المرتجعات المتتالية يساوي الحصة بالضبط ولا يزيد ولا يترك بقية (3-N3، 3-R1).
    """
    merged: dict = {}
    for item in items:
        line = SaleLine.objects.select_related("product").get(pk=item.sale_line_id, sale=sale)
        if (item.qty_milli is None) == (item.base_qty_milli is None):
            raise InvalidDocument("حدد كمية المرتجع بوحدة البيع أو بالوحدة الأساسية")
        if item.base_qty_milli is not None:
            check_milli(item.base_qty_milli)
            base_qty = item.base_qty_milli
        else:
            check_milli(item.qty_milli)
            base_qty = item.qty_milli * line.unit_factor_milli // MILLI
        entry = merged.setdefault(line.id, [line, 0])
        entry[1] += base_qty
    shares = _line_net_shares(sale, list(sale.lines.all()))
    prepared = []
    for line, base_qty in merged.values():
        agg = SalesReturnLine.objects.filter(
            sale_line=line, sales_return__status=DocumentStatus.POSTED
        ).aggregate(q=Sum("base_qty_milli"), a=Sum("amount"))
        returned_base, refunded = agg["q"] or 0, agg["a"] or 0
        left = line.base_qty_milli - returned_base
        if base_qty <= 0 or base_qty > left:
            raise InvalidDocument(
                f"{line.product.name_ar}: الكمية القابلة للرد {left / MILLI:g}", available=left
            )
        if not line.product.is_weighed and base_qty % MILLI:
            raise InvalidDocument(f"{line.product.name_ar}: كمية صحيحة فقط")
        amount = (
            round_to_pound(
                Decimal(shares[line.id]) * (returned_base + base_qty) / line.base_qty_milli
            )
            - refunded
        )
        qty_milli = base_qty * MILLI // line.unit_factor_milli  # للعرض بوحدة البيع
        prepared.append((line, qty_milli, base_qty, amount))
    return prepared


def quote_sales_return(sale_id, items: list[ReturnLineInput]) -> dict:
    """قيمة المرتجع المقترح كما سيحسبها الاعتماد تماماً، دون كتابة؛ الواجهة تعرضها ولا تحسبها."""
    sale = Sale.objects.get(pk=sale_id)
    if sale.status != DocumentStatus.POSTED or sale.reversal_of_id is not None:
        raise InvalidDocument("المرتجع من فاتورة معتمدة غير معكوسة فقط")
    prepared = _prepare_return_lines(sale, items)
    return {
        "total": sum(amount for *_, amount in prepared),
        "lines": [
            {
                "sale_line_id": str(line.id),
                "qty_milli": qty_milli,
                "base_qty_milli": base_qty,
                "amount": amount,
            }
            for line, qty_milli, base_qty, amount in prepared
        ],
    }


def post_sales_return(actor: User, data: ReturnInput, idempotency_key: str, now=None) -> PostResult:
    """مرتجع بيع: المخزون يعود بتكلفة البند، والتسوية بثلاثة أجزاء مجموعها قيمة المرتجع.

    لا نقد يخرج مقابل بضاعة لم تُسدَّد: الرد النقدي والرصيد المقدم من الجزء المسدَّد فقط.
    """
    _require_perm(actor, "sale.return", "مرتجع")
    if not data.reason.strip():
        raise InvalidDocument("سبب المرتجع إلزامي")
    for part, name in (
        (data.reduce_debt, "reduce_debt"),
        (data.cash_refund, "cash_refund"),
        (data.customer_credit, "customer_credit"),
    ):
        check_amount(part, name=name)
    if not data.lines:
        raise InvalidDocument("المرتجع بلا بنود")
    now = _now(now)

    def do():
        sale = Sale.objects.select_related("customer").get(pk=data.sale_id)
        if sale.status != DocumentStatus.POSTED or sale.reversal_of_id is not None:
            raise InvalidDocument("المرتجع من فاتورة معتمدة غير معكوسة فقط")
        shift = _open_shift(data.shift_id) if data.shift_id else None
        prepared = _prepare_return_lines(sale, data.lines)
        total = sum(amount for *_, amount in prepared)
        if total <= 0:
            raise InvalidDocument("قيمة المرتجع صفر")
        _assert_no_open_count([line.product for line, *_ in prepared])
        if data.reduce_debt + data.cash_refund + data.customer_credit != total:
            raise InvalidDocument("أجزاء التسوية لا تساوي قيمة المرتجع", total=total)

        entry = None
        unpaid = 0
        if sale.customer_id:
            entry = ReceivableEntry.objects.filter(
                source_type="sale", source_id=sale.id, kind=EntryKind.SALE
            ).first()
            unpaid = entry.remaining if entry is not None else 0
        if data.reduce_debt > unpaid:
            raise InvalidDocument(
                "تخفيض الدين يتجاوز المتبقي غير المسدَّد من الفاتورة", unpaid=unpaid
            )
        # ما سُدِّد فعلاً من الفاتورة: تخصيصات سندات الدفع فقط (لا إشعارات دائنة ولا إعفاءات)،
        # ناقص ما رُدّ منه نقداً أو رصيداً في مرتجعات سابقة
        if entry is not None:
            paid_total = (
                ReceiptAllocation.objects.filter(
                    entry=entry,
                    receipt__kind__in=(
                        ReceiptKind.SALE_PAYMENT,
                        ReceiptKind.COLLECTION,
                        ReceiptKind.BANK_CONFIRMATION,
                        ReceiptKind.CREDIT_APPLIED,
                    ),
                ).aggregate(s=Sum("amount"))["s"]
                or 0
            )
        else:
            paid_total = sale.total
        already_refunded = (
            SalesReturn.objects.filter(sale=sale, status=DocumentStatus.POSTED).aggregate(
                s=Sum("cash_refund") + Sum("customer_credit")
            )["s"]
            or 0
        )
        paid_part = max(paid_total - already_refunded, 0)
        if data.cash_refund + data.customer_credit > paid_part:
            raise InvalidDocument("لا نقد ولا رصيد يخرج مقابل بضاعة لم تُسدَّد", paid=paid_part)
        if data.cash_refund and shift is None:
            raise ShiftError("الرد النقدي يحتاج وردية مفتوحة")
        if (data.reduce_debt or data.customer_credit) and sale.customer_id is None:
            raise InvalidDocument("تخفيض الدين والرصيد المقدم يحتاجان عميلاً")

        ret = SalesReturn.objects.create(
            number=next_number("RET"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            sale=sale,
            shift=shift,
            reason=data.reason[:200],
            total=total,
            reduce_debt=data.reduce_debt,
            cash_refund=data.cash_refund,
            customer_credit=data.customer_credit,
        )
        for line, qty_milli, base_qty, amount in prepared:
            SalesReturnLine.objects.create(
                sales_return=ret,
                sale_line=line,
                qty_milli=qty_milli,
                base_qty_milli=base_qty,
                amount=amount,
                cost_milli=line.cost_milli,
            )
            bal = _balance(line.product)
            new = costing.receive(
                costing.Balance(bal.qty_milli, bal.avg_cost_milli), base_qty, line.cost_milli
            )
            bal.qty_milli, bal.avg_cost_milli = new.qty_milli, new.avg_cost_milli
            bal.save()
            StockMovement.objects.create(
                sequence=next_sequence(),
                run_id=runtime.RUN_ID,
                product=line.product,
                qty_milli=base_qty,
                cost_milli=line.cost_milli,
                kind=MovementKind.SALE_RETURN,
                document_type="sales_return",
                document_id=ret.id,
                created_by=actor,
            )
        if data.reduce_debt:
            note = _new_receipt(
                customer=sale.customer,
                kind=ReceiptKind.RETURN_CREDIT_NOTE,
                method=ReceiptMethod.CREDIT_NOTE,
                amount=data.reduce_debt,
                actor=actor,
                now=now,
                source_type="sales_return",
                source_id=ret.id,
            )
            allocation.allocate_to_entry(note, entry, data.reduce_debt, next_sequence)
        if data.customer_credit:
            rc = _new_receipt(
                customer=sale.customer,
                kind=ReceiptKind.RETURN_CREDIT,
                method=ReceiptMethod.CREDIT_NOTE,
                amount=data.customer_credit,
                actor=actor,
                now=now,
                source_type="sales_return",
                source_id=ret.id,
            )
            CustomerCredit.objects.create(
                customer=sale.customer,
                receipt=rc,
                amount=data.customer_credit,
                remaining=data.customer_credit,
            )
        if data.cash_refund:
            _cash_movement(shift, CashKind.REFUND, -data.cash_refund, "sales_return", ret.id, actor)
        if sale.customer_id:
            _refresh_customer(sale.customer)
        result = {
            "number": ret.number,
            "total": total,
            "reduce_debt": data.reduce_debt,
            "cash_refund": data.cash_refund,
            "customer_credit": data.customer_credit,
        }
        audit(actor, "sale.return", "sales_return", ret.id, {**result, "reason": data.reason})
        return ret.id, result

    return run_idempotent(idempotency_key, "sales_return", data.payload(), do)


# ---------- المصروفات والسحب من درج الوردية (N-006) ----------


def post_cash_out(
    actor: User,
    shift_id,
    kind: str,
    amount: int,
    reason: str,
    idempotency_key: str,
    *,
    category: str = "",
    now=None,
) -> PostResult:
    """مصروف أو سحب نقدي من الوردية المفتوحة. يظهر في ملخص الوردية ويخفّض النقد المتوقع."""
    _require_perm(actor, "cash.out", "مصروف أو سحب")
    if kind not in CashOutKind.values:
        raise InvalidDocument("النوع مصروف أو سحب")
    check_amount(amount, name="amount")
    if amount == 0:
        raise InvalidDocument("المبلغ صفر")
    if not reason.strip():
        raise InvalidDocument("السبب إلزامي")
    now = _now(now)
    payload = {
        "shift_id": str(shift_id),
        "kind": kind,
        "amount": amount,
        "reason": reason,
        "category": category,
    }

    def do():
        shift = _open_shift(shift_id)
        drawer = sum(m.amount for m in shift.movements.all())
        if amount > drawer:
            raise InvalidDocument("المبلغ أكبر من النقد المتوقع في الدرج", drawer=drawer)
        doc = CashOut.objects.create(
            number=next_number("EXP" if kind == CashOutKind.EXPENSE else "WDR"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            shift=shift,
            kind=kind,
            amount=amount,
            category=category[:60],
            reason=reason[:200],
        )
        _cash_movement(
            shift,
            CashKind.EXPENSE if kind == CashOutKind.EXPENSE else CashKind.WITHDRAWAL,
            -amount,
            "cash_out",
            doc.id,
            actor,
        )
        result = {
            "number": doc.number,
            "kind": kind,
            "amount": amount,
            "drawer_after": drawer - amount,
        }
        audit(actor, f"cash.{kind}", "cash_out", doc.id, {**result, "reason": reason})
        return doc.id, result

    return run_idempotent(idempotency_key, "cash_out", payload, do)


def reverse_cash_out(actor: User, cash_out_id, reason: str, idempotency_key: str, now=None):
    """عكس مصروف/سحب في وردية ما زالت مفتوحة: يعيد المبلغ إلى الدرج بمستند مقابل."""
    _require_perm(actor, "cash.out", "عكس مصروف أو سحب")
    if not reason.strip():
        raise InvalidDocument("سبب العكس إلزامي")
    now = _now(now)
    payload = {"cash_out_id": str(cash_out_id), "reason": reason}

    def do():
        orig = CashOut.objects.select_related("shift").get(pk=cash_out_id)
        if orig.status != DocumentStatus.POSTED or orig.reversal_of_id is not None:
            raise AlreadyReversed("المستند معكوس أو ليس معتمداً")
        if orig.shift.status != ShiftStatus.OPEN:
            raise ShiftError("الوردية مغلقة؛ يُصحَّح في الوردية الحالية بمستند جديد")
        rev = CashOut.objects.create(
            number=next_number("EXP" if orig.kind == CashOutKind.EXPENSE else "WDR"),
            status=DocumentStatus.POSTED,
            sequence=next_sequence(),
            run_id=runtime.RUN_ID,
            created_by=actor,
            posted_by=actor,
            posted_at=now,
            shift=orig.shift,
            kind=orig.kind,
            amount=-orig.amount,
            category=orig.category,
            reason=reason[:200],
            reversal_of=orig,
            reversal_reason=reason[:200],
        )
        _cash_movement(
            orig.shift,
            CashKind.EXPENSE if orig.kind == CashOutKind.EXPENSE else CashKind.WITHDRAWAL,
            orig.amount,
            "cash_out",
            rev.id,
            actor,
        )
        orig.status = DocumentStatus.REVERSED
        orig.save(update_fields=["status"])
        result = {"number": rev.number, "reverses": orig.number, "amount": orig.amount}
        audit(actor, "cash.out.reverse", "cash_out", orig.id, {**result, "reason": reason})
        return rev.id, result

    return run_idempotent(idempotency_key, "reverse_cash_out", payload, do)
