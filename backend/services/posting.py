"""أوامر الاعتماد — المسار الوحيد الذي يغيّر البيانات التجارية (ملف محمي — Fable فقط).

كل أمر: معاملة واحدة (`transaction_mode=IMMEDIATE` يأخذ قفل الكتابة الوحيد في SQLite)،
`idempotency_key` إلزامي، تسلسل عام، سجل تدقيق، وأرصدة مشتقة تُحدَّث داخل المعاملة.
لا signals. لا select_for_update.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from django.utils import timezone

from backend.accounts.models import RoleCode, User
from backend.cash.models import CashKind, CashMovement, Shift, ShiftClose, ShiftStatus
from backend.catalog.models import Product, ProductUnit
from backend.core import runtime
from backend.core.models import DocumentStatus
from backend.core.money import MILLI, check_amount, check_milli, line_total
from backend.inventory import costing
from backend.inventory.models import MovementKind, StockBalance, StockMovement
from backend.ledger import allocation
from backend.ledger.models import (
    CustomerCredit,
    CustomerReceipt,
    EntryKind,
    ReceiptAllocation,
    ReceiptKind,
    ReceiptMethod,
    ReceivableEntry,
)
from backend.ledger.position import compute_position
from backend.parties.models import Customer
from backend.sales.models import BankStatus, PaymentMethod, Sale, SaleLine, SalePayment

from ._tx import PostResult, audit, next_number, next_sequence, run_idempotent
from .exceptions import (
    AlreadyReversed,
    CreditLimitExceeded,
    InsufficientStock,
    InvalidDocument,
    PermissionDeniedError,
    ShiftError,
)

SALE_ROLES = {RoleCode.OWNER, RoleCode.MANAGER, RoleCode.CASHIER}
SUPERVISOR_ROLES = {RoleCode.OWNER, RoleCode.MANAGER}
STOCK_ROLES = {RoleCode.OWNER, RoleCode.MANAGER, RoleCode.STOCK}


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

    def payload(self) -> dict:
        return {
            "shift_id": self.shift_id,
            "lines": [ln.__dict__ for ln in self.lines],
            "payments": [p.__dict__ for p in self.payments],
            "customer_id": self.customer_id,
            "discount": self.discount,
            "note": self.note,
            "approved_by_id": self.approved_by_id,
        }


@dataclass
class PostedSale:
    sale: Sale
    lines: list[SaleLine] = field(default_factory=list)


# ---------- أدوات داخلية ----------


def _require_role(actor: User, roles: set, action: str) -> None:
    if not actor.is_active or actor.role_id not in roles:
        raise PermissionDeniedError(f"الدور {actor.role_id} لا يملك صلاحية: {action}")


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
    _require_role(actor, SALE_ROLES, "فتح وردية")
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
    _require_role(actor, SALE_ROLES, "إغلاق وردية")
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
    _require_role(actor, STOCK_ROLES, "رصيد مخزون افتتاحي")
    check_milli(qty_milli)
    check_milli(cost_milli, name="cost_milli")
    payload = {"product_id": str(product_id), "qty_milli": qty_milli, "cost_milli": cost_milli}

    def do():
        product = Product.objects.get(pk=product_id)
        if not product.is_weighed and qty_milli % MILLI:
            raise InvalidDocument("الصنف غير الموزون يقبل مضاعفات الوحدة فقط")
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
        if approver is None or approver.role_id not in SUPERVISOR_ROLES or not approver.is_active:
            raise CreditLimitExceeded("تجاوز سقف الدين يحتاج اعتماد مشرف", **info)
        info["approved_by"] = str(approver.id)
    return info


def post_sale(actor: User, data: SaleInput, idempotency_key: str, now=None) -> PostResult:
    _require_role(actor, SALE_ROLES, "بيع")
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
            approver = (
                User.objects.filter(pk=data.approved_by_id).first() if data.approved_by_id else None
            )
            # المعلّق يُعامل ديناً حتى يُؤكَّد
            credit_info = _check_credit(customer, credit_part + bank_part, approver)

        # المخزون: فحص الكفاية ثم الصرف بالمتوسط الحالي
        balances = {}
        for ln in prepared:
            bal = balances.setdefault(ln["product"].id, _balance(ln["product"]))
            if bal.qty_milli < ln["base_qty"]:
                raise InsufficientStock(
                    f"الكمية غير متوفرة: {ln['product'].name_ar}",
                    product_id=str(ln["product"].id),
                    available=bal.qty_milli,
                    requested=ln["base_qty"],
                )
            new, cost = costing.issue(
                costing.Balance(bal.qty_milli, bal.avg_cost_milli), ln["base_qty"]
            )
            bal.qty_milli = new.qty_milli
            ln["cost"] = cost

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

        if customer is not None:
            _refresh_customer(customer)
        result = {
            "number": sale.number,
            "total": total,
            "cash": cash_part,
            "bank_pending": bank_part,
            "credit": credit_part,
            **credit_info,
        }
        audit(actor, "sale.post", "sale", sale.id, result)
        return sale.id, result

    return run_idempotent(idempotency_key, "post_sale", data.payload(), do)


def confirm_bank_transfer(
    actor: User, payment_id, decision: str, idempotency_key: str, now=None
) -> PostResult:
    """تأكيد/رفض تحويل بنكك معلّق. التأكيد وحده يطفئ الدين (سند تأكيد مخصَّص على الفاتورة)."""
    _require_role(actor, SUPERVISOR_ROLES, "تأكيد تحويل")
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
                _, remaining = allocation.allocate_fifo(receipt, remaining, next_sequence)
            if remaining:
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
    _require_role(actor, SALE_ROLES, "تحصيل")
    check_amount(amount, name="amount")
    if amount == 0:
        raise InvalidDocument("مبلغ السند صفر")
    if method not in ReceiptMethod.values:
        raise InvalidDocument("وسيلة غير معروفة")
    if method == ReceiptMethod.BANK and not reference.strip():
        raise InvalidDocument("التحويل يحتاج مرجعاً")
    if manual_allocations:
        _require_role(actor, SUPERVISOR_ROLES, "تخصيص يدوي")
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
                entry = ReceivableEntry.objects.get(pk=entry_id, customer=customer)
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
    _require_role(actor, SUPERVISOR_ROLES, "عكس فاتورة")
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
        cash_paid = sum(p.amount for p in payments if p.method == PaymentMethod.CASH)
        shift = None
        if cash_paid:
            if not shift_id:
                raise ShiftError("رد النقد يحتاج وردية مفتوحة")
            shift = _open_shift(shift_id)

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
            if entry.allocations.exclude(receipt__source_id=sale.id).exists():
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
    _require_role(actor, SUPERVISOR_ROLES, "عكس سند")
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
        if orig.kind != ReceiptKind.COLLECTION:
            raise InvalidDocument("سندات الدفع مع الفاتورة تُعكس بعكس الفاتورة")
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
        if shift is not None:
            _cash_movement(shift, CashKind.REFUND, -orig.amount, "receipt", rev.id, actor)
        orig.status = DocumentStatus.REVERSED
        orig.save(update_fields=["status"])
        _refresh_customer(orig.customer)
        result = {"number": rev.number, "reverses": orig.number, "amount": orig.amount}
        audit(actor, "receipt.reverse", "receipt", orig.id, {**result, "reason": reason})
        return rev.id, result

    return run_idempotent(idempotency_key, "reverse_receipt", payload, do)
