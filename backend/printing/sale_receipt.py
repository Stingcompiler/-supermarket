"""إيصال بيع وإيصال سداد من المستندات المعتمدة (قيمها التاريخية كما حُفظت)."""

from django.db.models import Sum
from django.utils import timezone

from backend.cash.models import CashKind
from backend.core import store_settings
from backend.core.models import Store
from backend.sales.models import BankStatus, PaymentMethod, Sale

from .receipt import ReceiptData, ReceiptLine, money, qty

COPY_BANNER = "نسخة"


def receipt_lang() -> str:
    lang = store_settings.load().get("receipt_language", "ar")
    return lang if lang in ("ar", "en") else "ar"


def store_title(store, lang: str) -> str:
    if store is None:
        return ""
    return (store.name_latin or store.name) if lang == "en" else store.name


def product_name(product, lang: str) -> str:
    return (product.name_en or product.name_ar) if lang == "en" else product.name_ar


def sale_receipt(sale: Sale, *, copy: bool = False) -> ReceiptData:
    store = Store.objects.first()
    lang = receipt_lang()
    lines = [
        ReceiptLine(
            name=product_name(ln.product, lang),
            qty_milli=ln.qty_milli,
            unit_price=ln.unit_price,
            total=ln.total,
        )
        for ln in sale.lines.select_related("product")
    ]
    totals = []
    if sale.discount:
        totals.append(("الخصم", money(sale.discount)))
    paid = remaining = 0
    for p in sale.payments.all():
        if p.method == PaymentMethod.CASH:
            totals.append(("نقداً", money(p.amount)))
            paid += p.amount
        elif p.method == PaymentMethod.CREDIT:
            totals.append(("آجل على الحساب", money(p.amount)))
            remaining += p.amount
        elif p.bank_status == BankStatus.PENDING:
            totals.append(("تحويل بانتظار التأكيد", money(p.amount)))
            remaining += p.amount  # المعلّق ليس مدفوعاً (وثيقة التصميم 4.6)
        elif p.bank_status == BankStatus.REJECTED:
            totals.append(("تحويل مرفوض", money(p.amount)))
            remaining += p.amount
        else:
            totals.append(("تحويل بنكك", money(p.amount)))
            paid += p.amount
    if remaining:
        # وثيقة التصميم 9 (13): المدفوع والمتبقي صريحان حين لا يكون البيع مسدداً كله
        totals.append(("المدفوع", money(paid)))
        totals.append(("المتبقي على الحساب", money(remaining)))
    footer = [f"الكاشير: {sale.posted_by.display_name}"]
    if sale.customer:
        footer.insert(0, f"العميل: {sale.customer.name}")
    return ReceiptData(
        store_name=store_title(store, lang),
        lang=lang,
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
    lang = receipt_lang()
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
        store_name=store_title(store, lang),
        lang=lang,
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
    lang = receipt_lang()
    lines = []
    for rl in ret.lines.select_related(
        "sale_line__product__base_unit", "sale_line__product_unit__unit"
    ):
        sl = rl.sale_line
        # المرتجع بوحدة البيع إن كان مضاعفاً كاملاً لها، وإلا بالوحدة الأساسية (عبوة من كرتونة)
        if sl.product_unit_id and rl.base_qty_milli % sl.unit_factor_milli == 0:
            q, unit = rl.qty_milli, sl.product_unit.unit
        else:
            q, unit = rl.base_qty_milli, sl.product.base_unit
        unit_name = unit.name_en if lang == "en" and unit.name_en else unit.name_ar
        lines.append(
            ReceiptLine(
                name=product_name(sl.product, lang),
                qty_milli=q,
                unit_price=sl.unit_price,
                total=rl.amount,
                detail=f"{qty(q)} {unit_name}",
            )
        )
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
        store_name=store_title(store, lang),
        lang=lang,
        issued_at=timezone.localtime(ret.posted_at),
        lines=lines,
        total=ret.total,
        reference=ret.number,
        footer_lines=footer,
        banner=COPY_BANNER if copy else "",
        totals=totals,
        title="مرتجع مبيعات",
    )


def shift_receipt(shift, *, copy: bool = False) -> ReceiptData:
    """ملخص وردية مغلقة (وثيقة التصميم 9، الصف 13): القيم الثابتة كما حُفظت عند الإغلاق.

    النقد المتوقع والمعدود والفرق؛ ثم «خارج الدرج — لا يُعدّ» للآجل والتحويلات (للمطابقة فقط).
    """
    store = Store.objects.first()
    lang = receipt_lang()
    close = shift.close
    s = close.summary
    # ملخص الإغلاق المحفوظ لا يحمل دفعات الموردين (3-U1)؛ تُجمع من حركات الدرج نفسها
    supplier_payments = s.get("supplier_payments")
    if supplier_payments is None:
        supplier_payments = (
            shift.movements.filter(kind=CashKind.SUPPLIER_PAYMENT).aggregate(t=Sum("amount"))["t"]
            or 0
        )
    totals = [
        ("الرصيد الافتتاحي", money(s["opening_cash"])),
        ("مبيعات نقدية", money(s["cash_sales"])),
        ("تحصيل ديون نقداً", money(s["collections_cash"])),
        ("ردود نقدية", money(s["refunds"])),
        ("مصروفات", money(s["expenses"])),
        ("سحب", money(s["withdrawals"])),
        ("دفعات موردين نقداً", money(supplier_payments)),
        ("النقد المتوقع", money(close.expected_cash)),
        ("المعدود", money(close.counted_cash)),
        (
            "عجز" if close.difference < 0 else "زيادة" if close.difference > 0 else "الفرق",
            money(close.difference),
        ),
        ("خارج الدرج — لا يُعدّ", ""),
        ("مبيعات آجلة", money(s["credit_sales"])),
        ("بنكك مؤكد", money(s["bank_confirmed"])),
        ("بنكك معلّق", money(s["bank_pending"])),
    ]
    # التاريخ في سطر «تسمية/قيمة» لا في نص موسَّط: الترتيب ثنائي الاتجاه يقلب التاريخ داخل العربية
    opened = timezone.localtime(shift.opened_at).strftime("%Y-%m-%d  %H:%M")
    totals.insert(0, ("فُتحت", opened))
    footer = [f"أغلقها: {close.closed_by.display_name}"]
    if close.reason:
        footer.append(f"السبب: {close.reason}")
    return ReceiptData(
        store_name=store_title(store, lang),
        lang=lang,
        issued_at=timezone.localtime(close.closed_at),
        lines=[],
        total=None,
        reference=shift.number,
        footer_lines=footer,
        banner=COPY_BANNER if copy else "",
        title="ملخص وردية",
        totals=totals,
    )
