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
