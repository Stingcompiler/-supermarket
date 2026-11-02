"""إيصال بيع وإيصال سداد من المستندات المعتمدة (قيمها التاريخية كما حُفظت)."""

from django.utils import timezone

from backend.core.models import Store
from backend.sales.models import BankStatus, PaymentMethod, Sale

from .receipt import ReceiptData, ReceiptLine, money

COPY_BANNER = "نسخة"


def sale_receipt(sale: Sale, *, copy: bool = False) -> ReceiptData:
    store = Store.objects.first()
    lines = [
        ReceiptLine(
            name=ln.product.name_ar,
            qty_milli=ln.qty_milli,
            unit_price=ln.unit_price,
            total=ln.total,
        )
        for ln in sale.lines.select_related("product")
    ]
    totals = []
    if sale.discount:
        totals.append(("الخصم", money(sale.discount)))
    for p in sale.payments.all():
        if p.method == PaymentMethod.CASH:
            totals.append(("نقداً", money(p.amount)))
        elif p.method == PaymentMethod.CREDIT:
            totals.append(("آجل على الحساب", money(p.amount)))
        elif p.bank_status == BankStatus.PENDING:
            totals.append(("تحويل بانتظار التأكيد", money(p.amount)))
        else:
            totals.append(("تحويل بنكك", money(p.amount)))
    footer = [f"الكاشير: {sale.posted_by.display_name}"]
    if sale.customer:
        footer.insert(0, f"العميل: {sale.customer.name}")
    return ReceiptData(
        store_name=store.name if store else "",
        issued_at=timezone.localtime(sale.posted_at),
        lines=lines,
        total=sale.total,
        reference=sale.number,
        footer_lines=footer,
        banner=COPY_BANNER if copy else "",
        totals=totals,
    )


def payment_receipt(receipt, *, copy: bool = False) -> ReceiptData:
    """إيصال سداد دين: ليس فاتورة ولا مبيعات. يُطبع بعد اعتماد السند."""
    from backend.ledger.position import compute_position

    store = Store.objects.first()
    pos = compute_position(receipt.customer_id)
    method = {"cash": "نقداً", "bank": "تحويل بنكك", "credit": "من الرصيد المقدم"}.get(
        receipt.method, receipt.method
    )
    totals = [("الوسيلة", method)]
    if receipt.reference:
        totals.append(("المرجع", receipt.reference))
    totals.append(("الدين بعد السداد", money(pos.receivable)))
    if pos.credit:
        totals.append(("رصيد مقدم", money(pos.credit)))
    return ReceiptData(
        store_name=store.name if store else "",
        issued_at=timezone.localtime(receipt.posted_at),
        lines=[],
        total=receipt.amount,
        reference=receipt.number,
        footer_lines=[
            f"العميل: {receipt.customer.name}",
            "تحصيل دين — ليس مبيعات",
            f"المستلم: {receipt.posted_by.display_name}",
        ],
        banner=COPY_BANNER if copy else "",
        totals=totals,
        title="إيصال سداد",
    )


def return_receipt(ret, *, copy: bool = False) -> ReceiptData:
    store = Store.objects.first()
    lines = [
        ReceiptLine(
            name=rl.sale_line.product.name_ar,
            qty_milli=rl.qty_milli,
            unit_price=rl.sale_line.unit_price,
            total=rl.amount,
        )
        for rl in ret.lines.select_related("sale_line__product")
    ]
    totals = []
    if ret.reduce_debt:
        totals.append(("خُصم من الدين", money(ret.reduce_debt)))
    if ret.cash_refund:
        totals.append(("رُد نقداً", money(ret.cash_refund)))
    if ret.customer_credit:
        totals.append(("رصيد مقدم للعميل", money(ret.customer_credit)))
    footer = [f"عن الفاتورة: {ret.sale.number}", f"السبب: {ret.reason}"]
    if ret.sale.customer_id:
        footer.insert(0, f"العميل: {ret.sale.customer.name}")
    return ReceiptData(
        store_name=store.name if store else "",
        issued_at=timezone.localtime(ret.posted_at),
        lines=lines,
        total=ret.total,
        reference=ret.number,
        footer_lines=footer,
        banner=COPY_BANNER if copy else "",
        totals=totals,
        title="مرتجع مبيعات",
    )
