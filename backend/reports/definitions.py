"""تعريفات التقارير (أمر العمل 6.6). كل تقرير موثّق في REPORTS.md بنفس الرمز.

قواعد مشتركة:
- الفاتورة المعكوسة لا تُحذف: الأصل يُحسب في «المبيعات» وسند العكس (قيمه سالبة) في «الملغى».
- المسودات لا تدخل أي تقرير. المستند المعكوس وسند عكسه يظهران معاً.
- التحصيل القديم (سداد دين) منفصل دائماً عن مبيعات اليوم.
- التكلفة تاريخية كما ثُبِّتت عند الاعتماد؛ البنود المؤقتة (بيع برصيد سالب) تُبرَز ولا تُخفى.
"""

from __future__ import annotations

from collections import defaultdict

from backend.core.models import DocumentStatus

from .base import (
    DATE,
    DATETIME,
    INT,
    MONEY,
    QTY,
    Column,
    Params,
    Report,
    cost_of,
    milli_to_pounds,
)


def _day(ts) -> str:
    from django.utils import timezone

    return timezone.localtime(ts).date().isoformat()


def _sum_rows(rows: list[dict], keys) -> dict:
    return {k: sum(r.get(k) or 0 for r in rows) for k in keys}


# ---------------- المبيعات ----------------


def sales_summary(p: Params) -> dict:
    from backend.sales.models import Sale, SalesReturn

    days: dict = defaultdict(
        lambda: {"invoices": 0, "gross": 0, "discount": 0, "sales": 0, "voided": 0, "returns": 0}
    )
    sales = Sale.objects.filter(posted_at__gte=p.start, posted_at__lt=p.end).only(
        "posted_at", "subtotal", "discount", "total", "reversal_of_id"
    )
    for s in sales:
        d = days[_day(s.posted_at)]
        if s.reversal_of_id:
            d["voided"] += s.total  # سالب
        else:
            d["invoices"] += 1
            d["gross"] += s.subtotal
            d["discount"] += s.discount
            d["sales"] += s.total
    returns = SalesReturn.objects.filter(
        posted_at__gte=p.start, posted_at__lt=p.end, status=DocumentStatus.POSTED
    )
    for r in returns:
        days[_day(r.posted_at)]["returns"] += r.total
    rows = []
    for day in sorted(days):
        d = days[day]
        rows.append({"day": day, **d, "net": d["sales"] + d["voided"] - d["returns"]})
    keys = ("invoices", "gross", "discount", "sales", "voided", "returns", "net")
    return {
        "rows": rows,
        "totals": _sum_rows(rows, keys),
        "notes": [
            "الصافي = المبيعات + الملغى (سالب) − المرتجعات. التحصيل القديم ليس مبيعات ولا يدخل هنا."
        ],
    }


def collections(p: Params) -> dict:
    """حسب الوردية والموظف: وسائل دفع مبيعات الفترة، ثم التحصيل القديم منفصلاً."""
    from backend.ledger.models import CustomerReceipt, ReceiptKind
    from backend.sales.models import BankStatus, PaymentMethod, SalePayment

    groups: dict = defaultdict(
        lambda: {
            "sales_cash": 0,
            "sales_bank": 0,
            "bank_pending": 0,
            "credit_sales": 0,
            "old_cash": 0,
            "old_bank": 0,
        }
    )
    payments = SalePayment.objects.filter(
        sale__posted_at__gte=p.start, sale__posted_at__lt=p.end, sale__reversal_of__isnull=True
    ).select_related("sale__shift", "sale__posted_by")
    for pay in payments:
        if pay.sale.status == DocumentStatus.REVERSED:
            continue  # الفاتورة الملغاة لا تُحسب تحصيلاً
        key = (pay.sale.shift.number, pay.sale.posted_by.display_name)
        g = groups[key]
        if pay.method == PaymentMethod.CASH:
            g["sales_cash"] += pay.amount
        elif pay.method == PaymentMethod.CREDIT:
            g["credit_sales"] += pay.amount
        elif pay.bank_status == BankStatus.PENDING:
            g["bank_pending"] += pay.amount
        elif pay.bank_status == BankStatus.CONFIRMED:
            g["sales_bank"] += pay.amount
    receipts = CustomerReceipt.objects.filter(
        posted_at__gte=p.start, posted_at__lt=p.end, kind=ReceiptKind.COLLECTION
    ).select_related("shift", "posted_by")
    for r in receipts:
        key = (r.shift.number if r.shift_id else "—", r.posted_by.display_name)
        g = groups[key]
        if r.method == "cash":
            g["old_cash"] += r.amount  # السند العكسي سالب فيُطرح
        elif r.method == "bank":
            g["old_bank"] += r.amount
    rows = [
        {"shift": shift, "employee": emp, **vals} for (shift, emp), vals in sorted(groups.items())
    ]
    keys = ("sales_cash", "sales_bank", "bank_pending", "credit_sales", "old_cash", "old_bank")
    return {
        "rows": rows,
        "totals": _sum_rows(rows, keys),
        "notes": [
            "تحويل بنكك المعلّق لا يُعد تحصيلاً حتى يُؤكَّد، ولا يدخل النقد المتوقع.",
            "التحصيل القديم سداد ديون سابقة؛ ليس مبيعات هذه الفترة.",
        ],
    }


def expenses(p: Params) -> dict:
    from backend.cash.models import CashOut

    qs = (
        CashOut.objects.filter(posted_at__gte=p.start, posted_at__lt=p.end)
        .select_related("shift", "posted_by")
        .order_by("sequence")
    )
    rows = [
        {
            "at": c.posted_at.isoformat(),
            "number": c.number,
            "kind": c.get_kind_display(),
            "category": c.category,
            "reason": c.reason,
            "shift": c.shift.number,
            "by": c.posted_by.display_name,
            "amount": c.amount,  # سند العكس مخزَّن بقيمة سالبة
            "_reversed": c.status == DocumentStatus.REVERSED or bool(c.reversal_of_id),
        }
        for c in qs
    ]
    return {
        "rows": rows,
        "totals": _sum_rows(rows, ("amount",)),
        "notes": ["المصروف المعكوس يظهر مع سند عكسه بقيمة سالبة."],
    }


# ---------------- المخزون ----------------


def _products():
    from backend.catalog.models import Product

    return Product.objects.filter(is_active=True).select_related("base_unit", "balance")


def stock_balance(p: Params) -> dict:
    rows = []
    for prod in _products().order_by("name_ar"):
        bal = getattr(prod, "balance", None)
        qty = bal.qty_milli if bal else 0
        avg = bal.avg_cost_milli if bal else 0
        rows.append(
            {
                "sku": prod.sku,
                "product": prod.name_ar,
                "unit": prod.base_unit.name_ar,
                "qty": qty,
                "reorder": prod.reorder_level_milli,
                "low": "منخفض"
                if prod.reorder_level_milli and qty <= prod.reorder_level_milli
                else "",
                "avg_cost": milli_to_pounds(avg),
                "value": milli_to_pounds(cost_of(avg, qty)) if qty > 0 else 0,
            }
        )
    return {
        "rows": rows,
        "totals": _sum_rows(rows, ("value",)),
        "notes": ["القيمة بمتوسط التكلفة المرجّح الحالي؛ الرصيد السالب لا يُقيَّم."],
    }


def low_stock(p: Params) -> dict:
    rows = [r for r in stock_balance(p)["rows"] if r["low"]]
    return {"rows": rows, "totals": {}, "notes": ["الأصناف التي بلغ رصيدها حد الطلب أو دونه."]}


def stock_movements(p: Params) -> dict:
    from backend.inventory.models import StockMovement

    agg: dict = defaultdict(lambda: {"in_qty": 0, "out_qty": 0, "count": 0})
    qs = StockMovement.objects.filter(created_at__gte=p.start, created_at__lt=p.end).select_related(
        "product__base_unit"
    )
    names = {}
    for m in qs:
        key = (m.product_id, m.kind)
        names[key] = (m.product.name_ar, m.product.base_unit.name_ar, m.get_kind_display())
        a = agg[key]
        a["count"] += 1
        if m.qty_milli >= 0:
            a["in_qty"] += m.qty_milli
        else:
            a["out_qty"] += -m.qty_milli
    rows = [
        {
            "product": names[k][0],
            "unit": names[k][1],
            "kind": names[k][2],
            **v,
            "net": v["in_qty"] - v["out_qty"],
        }
        for k, v in sorted(agg.items(), key=lambda kv: (names[kv[0]][0], names[kv[0]][2]))
    ]
    return {"rows": rows, "totals": {}, "notes": []}


def damaged(p: Params) -> dict:
    from backend.inventory.models import Adjustment, AdjustmentReason

    qs = (
        Adjustment.objects.filter(
            posted_at__gte=p.start,
            posted_at__lt=p.end,
            reason__in=[AdjustmentReason.DAMAGED, AdjustmentReason.EXPIRED, AdjustmentReason.LOST],
        )
        .exclude(status="draft")
        .select_related("product__base_unit")
        .order_by("posted_at")
    )
    rows = [
        {
            "at": a.posted_at.isoformat(),
            "number": a.number or "",
            "product": a.product.name_ar,
            "unit": a.product.base_unit.name_ar,
            "reason": a.get_reason_display(),
            "qty": a.qty_milli,
            "cost": milli_to_pounds(cost_of(a.cost_milli or 0, -a.qty_milli))
            if a.qty_milli < 0
            else 0,
            "status": "معكوس" if a.status == "reversed" else "",
        }
        for a in qs
    ]
    live = [r for r in rows if not r["status"]]
    return {
        "rows": rows,
        "totals": _sum_rows(live, ("cost",)),
        "notes": ["التسوية المعكوسة تظهر ولا تدخل الإجمالي. التكلفة كما ثُبِّتت عند الاعتماد."],
    }


# ---------------- المشتريات والموردون ----------------


def purchases(p: Params) -> dict:
    from backend.purchases.models import Purchase, PurchaseReturn

    agg: dict = defaultdict(lambda: {"count": 0, "purchases": 0, "returns": 0})
    for pur in (
        Purchase.objects.filter(
            posted_at__gte=p.start, posted_at__lt=p.end, reversal_of__isnull=True
        )
        .exclude(status=DocumentStatus.DRAFT)
        .select_related("supplier")
    ):
        a = agg[pur.supplier.name]
        a["count"] += 1
        a["purchases"] += pur.total
    for ret in (
        PurchaseReturn.objects.filter(
            posted_at__gte=p.start, posted_at__lt=p.end, reversal_of__isnull=True
        )
        .exclude(status=DocumentStatus.DRAFT)
        .select_related("purchase__supplier")
    ):
        agg[ret.purchase.supplier.name]["returns"] += ret.total
    rows = [
        {"supplier": name, **v, "net": v["purchases"] - v["returns"]}
        for name, v in sorted(agg.items())
    ]
    return {
        "rows": rows,
        "totals": _sum_rows(rows, ("count", "purchases", "returns", "net")),
        "notes": ["المسودات لا تدخل. الشراء المعتمد بالتكلفة المسجلة في مستنده."],
    }


def supplier_balances(p: Params) -> dict:
    from backend.ledger.payables import outstanding
    from backend.parties.models import Supplier

    rows = []
    for s in Supplier.objects.order_by("name"):
        bal = outstanding(s.id)
        if bal:
            rows.append({"supplier": s.name, "phone": s.phone, "payable": bal})
    return {"rows": rows, "totals": _sum_rows(rows, ("payable",)), "notes": []}


# ---------------- الربح الإجمالي ----------------


def gross_profit(p: Params) -> dict:
    """الإيراد من قيم الفواتير التاريخية والتكلفة كما ثُبِّتت عند البيع. لا «صافي ربح»."""
    from backend.sales.models import Sale, SaleLine, SalesReturn, SalesReturnLine

    days: dict = defaultdict(
        lambda: {"revenue": 0, "cost_m": 0, "provisional_lines": 0, "provisional_m": 0}
    )
    sales = Sale.objects.filter(
        posted_at__gte=p.start, posted_at__lt=p.end, reversal_of__isnull=True
    ).exclude(status=DocumentStatus.REVERSED)
    sale_day = {s.id: _day(s.posted_at) for s in sales.only("id", "posted_at")}
    for s in sales.only("posted_at", "total"):
        days[_day(s.posted_at)]["revenue"] += s.total
    # ربط بالجدول لا قائمة معرّفات: SQLite يرفض أكثر من 32,766 متغيراً في الاستعلام الواحد
    for ln in SaleLine.objects.filter(sale__in=sales.values("id")).only(
        "sale_id", "cost_milli", "base_qty_milli", "cost_provisional"
    ):
        if ln.sale_id not in sale_day:
            continue  # بيع اعتُمد بين الاستعلامين: يدخل التقرير التالي كاملاً لا بتكلفته وحدها
        d = days[sale_day[ln.sale_id]]
        c = cost_of(ln.cost_milli, ln.base_qty_milli)
        d["cost_m"] += c
        if ln.cost_provisional:
            d["provisional_lines"] += 1
            d["provisional_m"] += c
    returns = SalesReturn.objects.filter(
        posted_at__gte=p.start, posted_at__lt=p.end, status=DocumentStatus.POSTED
    )
    ret_day = {r.id: _day(r.posted_at) for r in returns}
    for r in returns:
        days[ret_day[r.id]]["revenue"] -= r.total
    for rl in SalesReturnLine.objects.filter(sales_return__in=returns.values("id")):
        if rl.sales_return_id not in ret_day:
            continue
        days[ret_day[rl.sales_return_id]]["cost_m"] -= cost_of(rl.cost_milli, rl.base_qty_milli)
    rows = []
    for day in sorted(days):
        d = days[day]
        cost = milli_to_pounds(d["cost_m"])
        rows.append(
            {
                "day": day,
                "revenue": d["revenue"],
                "cost": cost,
                "gross": d["revenue"] - cost,
                "provisional_lines": d["provisional_lines"],
                "provisional_cost": milli_to_pounds(d["provisional_m"]),
            }
        )
    notes = [
        "ربح إجمالي فقط (الإيراد − تكلفة البضاعة المباعة)؛ لا يشمل المصروفات وليس «صافي ربح».",
        "الإيراد بعد الخصومات والمرتجعات.",
        "التكلفة كما ثُبِّتت عند كل بيع ولا تتغير بتغيّر سعر الشراء لاحقاً.",
    ]
    if any(r["provisional_lines"] for r in rows):
        notes.append("بنود بتكلفة مؤقتة (بيع برصيد سالب بآخر متوسط معروف): الربح في أيامها تقديري.")
    return {
        "rows": rows,
        "totals": _sum_rows(
            rows, ("revenue", "cost", "gross", "provisional_lines", "provisional_cost")
        ),
        "notes": notes,
    }


# ---------------- الديون ----------------


def debt_aging(p: Params) -> dict:
    from backend.ledger.aging import BUCKETS, customer_aging
    from backend.parties.models import Customer

    data = customer_aging(as_of=p.date_to)
    names = dict(Customer.objects.filter(pk__in=data["customers"]).values_list("id", "name"))
    rows = [
        {"customer": names.get(cid, ""), **{b: v[b] for b in BUCKETS}, "total": v["total"]}
        for cid, v in sorted(data["customers"].items(), key=lambda kv: -kv[1]["total"])
    ]
    return {
        "rows": rows,
        "totals": {**{b: data["totals"][b] for b in BUCKETS}, "total": data["totals"]["total"]},
        "notes": ["الأعمار من تاريخ الاستحقاق حتى نهاية الفترة المختارة."],
    }


def debts_due(p: Params) -> dict:
    from backend.ledger.models import ReceivableEntry

    agg: dict = defaultdict(lambda: {"overdue": 0, "oldest": None, "entries": 0})
    qs = ReceivableEntry.objects.filter(
        remaining__gt=0, reversed_by__isnull=True, due_date__lt=p.date_to
    ).select_related("customer")
    names = {}
    for e in qs:
        names[e.customer_id] = (e.customer.name, e.customer.phone)
        a = agg[e.customer_id]
        a["overdue"] += e.remaining
        a["entries"] += 1
        if a["oldest"] is None or e.due_date < a["oldest"]:
            a["oldest"] = e.due_date
    rows = [
        {
            "customer": names[cid][0],
            "phone": names[cid][1],
            "entries": v["entries"],
            "oldest": v["oldest"].isoformat(),
            "overdue": v["overdue"],
        }
        for cid, v in sorted(agg.items(), key=lambda kv: kv[1]["oldest"])
    ]
    return {"rows": rows, "totals": _sum_rows(rows, ("overdue",)), "notes": []}


# ---------------- السجلات ----------------


def audit_log(p: Params) -> dict:
    from backend.core.models import AuditEvent

    qs = (
        AuditEvent.objects.filter(created_at__gte=p.start, created_at__lt=p.end)
        .select_related("actor")
        .order_by("sequence")
    )
    action = (p.extra.get("action") or "").strip()
    if action:
        qs = qs.filter(action__startswith=action)
    rows = [
        {
            "at": e.created_at.isoformat(),
            "actor": e.actor.display_name if e.actor else "",
            "action": e.action,
            "target": e.target_type,
        }
        for e in qs[:5000]
    ]
    return {"rows": rows, "totals": {}, "notes": ["حتى 5000 حدث للفترة الواحدة."]}


def backups(p: Params) -> dict:
    from backend.backup.models import BackupJob

    qs = BackupJob.objects.filter(started_at__gte=p.start, started_at__lt=p.end).select_related(
        "started_by", "artifact"
    )
    rows = []
    for j in qs.order_by("started_at"):
        art = getattr(j, "artifact", None)
        rows.append(
            {
                "at": j.started_at.isoformat(),
                "trigger": j.get_trigger_display(),
                "status": j.get_status_display(),
                "destination": j.destination_volume_id or j.destination_dir,
                "by": j.started_by.display_name if j.started_by else "",
                "size": art.size_bytes if art else None,
                "error": j.error,
            }
        )
    return {"rows": rows, "totals": {}, "notes": []}


# ---------------- السجل ----------------

C = Column
REPORTS: dict[str, Report] = {
    r.code: r
    for r in (
        Report(
            "sales_summary",
            "ملخص المبيعات اليومي",
            "sales",
            "reports.view",
            (
                C("day", "اليوم", DATE),
                C("invoices", "عدد الفواتير", INT),
                C("gross", "قبل الخصم", MONEY),
                C("discount", "الخصومات", MONEY),
                C("sales", "المبيعات", MONEY),
                C("voided", "الملغى", MONEY),
                C("returns", "المرتجعات", MONEY),
                C("net", "الصافي", MONEY),
            ),
            sales_summary,
        ),
        Report(
            "collections",
            "التحصيل حسب الوردية والموظف",
            "sales",
            "reports.view",
            (
                C("shift", "الوردية"),
                C("employee", "الموظف"),
                C("sales_cash", "مبيعات نقداً", MONEY),
                C("sales_bank", "مبيعات بنكك مؤكدة", MONEY),
                C("bank_pending", "بنكك معلّق", MONEY),
                C("credit_sales", "مبيعات آجلة", MONEY),
                C("old_cash", "تحصيل قديم نقداً", MONEY),
                C("old_bank", "تحصيل قديم بنكك", MONEY),
            ),
            collections,
        ),
        Report(
            "gross_profit",
            "الربح الإجمالي بالتكلفة التاريخية",
            "sales",
            "cost.view",
            (
                C("day", "اليوم", DATE),
                C("revenue", "الإيراد", MONEY),
                C("cost", "تكلفة المبيع", MONEY),
                C("gross", "الربح الإجمالي", MONEY),
                C("provisional_lines", "بنود مؤقتة", INT),
                C("provisional_cost", "تكلفة مؤقتة", MONEY),
            ),
            gross_profit,
            needs_cost=True,
        ),
        Report(
            "expenses",
            "المصروفات والسحب",
            "cash",
            "reports.view",
            (
                C("at", "الوقت", DATETIME),
                C("number", "المستند"),
                C("kind", "النوع"),
                C("category", "البند"),
                C("reason", "السبب"),
                C("shift", "الوردية"),
                C("by", "بواسطة"),
                C("amount", "المبلغ", MONEY),
            ),
            expenses,
        ),
        Report(
            "stock_balance",
            "أرصدة المخزون",
            "stock",
            "reports.view",
            (
                C("sku", "الرمز"),
                C("product", "الصنف"),
                C("unit", "الوحدة"),
                C("qty", "الرصيد", QTY),
                C("reorder", "حد الطلب", QTY),
                C("low", "الحالة"),
                C("avg_cost", "متوسط التكلفة", MONEY, cost=True),
                C("value", "القيمة", MONEY, cost=True),
            ),
            stock_balance,
            period=False,
        ),
        Report(
            "low_stock",
            "الأصناف المنخفضة",
            "stock",
            "reports.view",
            (
                C("sku", "الرمز"),
                C("product", "الصنف"),
                C("unit", "الوحدة"),
                C("qty", "الرصيد", QTY),
                C("reorder", "حد الطلب", QTY),
            ),
            low_stock,
            period=False,
        ),
        Report(
            "stock_movements",
            "حركات المخزون",
            "stock",
            "reports.view",
            (
                C("product", "الصنف"),
                C("unit", "الوحدة"),
                C("kind", "نوع الحركة"),
                C("count", "عدد الحركات", INT),
                C("in_qty", "داخل", QTY),
                C("out_qty", "خارج", QTY),
                C("net", "الصافي", QTY),
            ),
            stock_movements,
        ),
        Report(
            "damaged",
            "التالف والمنتهي والفاقد",
            "stock",
            "reports.view",
            (
                C("at", "الوقت", DATETIME),
                C("number", "المستند"),
                C("product", "الصنف"),
                C("unit", "الوحدة"),
                C("reason", "السبب"),
                C("qty", "الكمية", QTY),
                C("cost", "التكلفة", MONEY, cost=True),
                C("status", "الحالة"),
            ),
            damaged,
        ),
        Report(
            "purchases",
            "المشتريات حسب المورد",
            "purchases",
            "purchase.manage",
            (
                C("supplier", "المورد"),
                C("count", "عدد الفواتير", INT),
                C("purchases", "المشتريات", MONEY),
                C("returns", "المرتجعات", MONEY),
                C("net", "الصافي", MONEY),
            ),
            purchases,
        ),
        Report(
            "supplier_balances",
            "أرصدة الموردين",
            "purchases",
            "purchase.manage",
            (
                C("supplier", "المورد"),
                C("phone", "الهاتف"),
                C("payable", "المستحق للمورد", MONEY),
            ),
            supplier_balances,
            period=False,
        ),
        Report(
            "debt_aging",
            "أعمار الديون",
            "debts",
            "reports.view",
            (
                C("customer", "العميل"),
                C("not_due", "غير مستحق", MONEY),
                C("d1_30", "1–30 يوماً", MONEY),
                C("d31_60", "31–60 يوماً", MONEY),
                C("d61_90", "61–90 يوماً", MONEY),
                C("d90_plus", "أكثر من 90", MONEY),
                C("total", "الإجمالي", MONEY),
            ),
            debt_aging,
            period=False,
        ),
        Report(
            "debts_due",
            "الديون المستحقة",
            "debts",
            "reports.view",
            (
                C("customer", "العميل"),
                C("phone", "الهاتف"),
                C("entries", "عدد القيود", INT),
                C("oldest", "أقدم استحقاق", DATE),
                C("overdue", "المستحق المتأخر", MONEY),
            ),
            debts_due,
            period=False,
        ),
        Report(
            "audit_log",
            "سجل العمليات الحساسة",
            "logs",
            "audit.view",
            (
                C("at", "الوقت", DATETIME),
                C("actor", "المستخدم"),
                C("action", "العملية"),
                C("target", "الهدف"),
            ),
            audit_log,
        ),
        Report(
            "backups",
            "سجل النسخ الاحتياطي",
            "logs",
            "reports.view",
            (
                C("at", "الوقت", DATETIME),
                C("trigger", "المصدر"),
                C("status", "النتيجة"),
                C("destination", "الوجهة"),
                C("by", "بواسطة"),
                C("size", "الحجم (بايت)", INT),
                C("error", "الخطأ"),
            ),
            backups,
        ),
    )
}

GROUPS = {
    "sales": "المبيعات والتحصيل",
    "cash": "الصندوق",
    "stock": "المخزون",
    "purchases": "المشتريات والموردون",
    "debts": "الديون",
    "logs": "السجلات",
}
