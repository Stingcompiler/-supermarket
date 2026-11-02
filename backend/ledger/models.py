"""دفتر ديون العملاء: قيود مستحقة، سندات قبض، تخصيصات، رصيد مقدم.

- دين العميل = مجموع `remaining` في القيود الموجبة.
- التحصيل ليس مبيعات: السند مستند مستقل. الزائد عن المستحق `CustomerCredit` لا إيراد.
- لا حذف: التصحيح بسند عكسي (`reversal_of`) بقيم سالبة.
"""

from django.db import models

from backend.core.models import Document, UUIDModel


class EntryKind(models.TextChoices):
    SALE = "sale", "فاتورة"
    SALE_REVERSAL = "sale_reversal", "عكس فاتورة"
    OPENING_BALANCE = "opening_balance", "رصيد افتتاحي"


class ReceivableEntry(UUIDModel):
    customer = models.ForeignKey(
        "parties.Customer", on_delete=models.PROTECT, related_name="receivables"
    )
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    kind = models.CharField(max_length=16, choices=EntryKind.choices)
    amount = models.BigIntegerField()  # موجب مستحق؛ سالب لعكس قيد
    remaining = models.BigIntegerField()  # ما لم يُخصَّص بعد (صفر للسالب)
    due_date = models.DateField()
    source_type = models.CharField(max_length=32)
    source_id = models.UUIDField()
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_receivable_entry"
        ordering = ["sequence"]


class ReceiptKind(models.TextChoices):
    SALE_PAYMENT = "sale_payment", "دفع مع الفاتورة"
    COLLECTION = "collection", "تحصيل دين"
    BANK_CONFIRMATION = "bank_confirmation", "تأكيد تحويل"
    CREDIT_APPLIED = "credit_applied", "تطبيق رصيد مقدم"
    WRITE_OFF = "write_off", "إعفاء"
    RETURN_CREDIT_NOTE = "return_credit_note", "إشعار دائن من مرتجع"
    RETURN_CREDIT = "return_credit", "رصيد مقدم من مرتجع"


class ReceiptMethod(models.TextChoices):
    CASH = "cash", "نقد"
    BANK = "bank", "بنكك"
    CREDIT = "credit", "رصيد مقدم"
    WAIVER = "waiver", "إعفاء"
    CREDIT_NOTE = "credit_note", "إشعار دائن"


class CustomerReceipt(Document):
    customer = models.ForeignKey(
        "parties.Customer", on_delete=models.PROTECT, related_name="receipts"
    )
    kind = models.CharField(max_length=20, choices=ReceiptKind.choices)
    method = models.CharField(max_length=12, choices=ReceiptMethod.choices)
    amount = models.BigIntegerField()  # سالب للسند العكسي
    reference = models.CharField(max_length=80, blank=True)
    received_by = models.CharField(max_length=80, blank=True)  # المستلم الفعلي
    shift = models.ForeignKey(
        "cash.Shift", null=True, blank=True, on_delete=models.PROTECT, related_name="receipts"
    )
    source_type = models.CharField(max_length=32, blank=True)
    source_id = models.UUIDField(null=True, blank=True)

    class Meta(Document.Meta):
        db_table = "ledger_customer_receipt"


class ReceiptAllocation(UUIDModel):
    receipt = models.ForeignKey(
        CustomerReceipt, on_delete=models.PROTECT, related_name="allocations"
    )
    entry = models.ForeignKey(ReceivableEntry, on_delete=models.PROTECT, related_name="allocations")
    amount = models.BigIntegerField()  # سالب عند عكس السند
    sequence = models.BigIntegerField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_receipt_allocation"
        ordering = ["sequence"]


class CustomerCredit(UUIDModel):
    """زائد سند لم يُخصَّص: رصيد مقدم للعميل. يُستهلك في سداد لاحق (المرحلة 4)."""

    customer = models.ForeignKey(
        "parties.Customer", on_delete=models.PROTECT, related_name="credits"
    )
    receipt = models.ForeignKey(CustomerReceipt, on_delete=models.PROTECT, related_name="credits")
    amount = models.BigIntegerField()
    remaining = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_customer_credit"


# ---------- دفتر الموردين ----------


class PayableKind(models.TextChoices):
    PURCHASE = "purchase", "فاتورة شراء"
    PURCHASE_RETURN = "purchase_return", "مرتجع شراء"
    OPENING_BALANCE = "opening_balance", "رصيد افتتاحي"


class PayableEntry(UUIDModel):
    """قيد مستحق لمورد؛ موجب للشراء، سالب للمرتجع. مستحق المورد = مجموع `remaining` الموقَّع."""

    supplier = models.ForeignKey(
        "parties.Supplier", on_delete=models.PROTECT, related_name="payables"
    )
    sequence = models.BigIntegerField(db_index=True)
    run_id = models.CharField(max_length=32)
    kind = models.CharField(max_length=16, choices=PayableKind.choices)
    amount = models.BigIntegerField()
    remaining = models.BigIntegerField()
    due_date = models.DateField()
    source_type = models.CharField(max_length=32)
    source_id = models.UUIDField()
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_payable_entry"
        ordering = ["sequence"]


class PayableAllocation(UUIDModel):
    """تخصيص دفعة مورد (purchases.SupplierPayment) على قيد مستحق."""

    payment_id = models.UUIDField(db_index=True)
    entry = models.ForeignKey(PayableEntry, on_delete=models.PROTECT, related_name="allocations")
    amount = models.BigIntegerField()
    sequence = models.BigIntegerField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_payable_allocation"
        ordering = ["sequence"]


class CustomerCreditUse(UUIDModel):
    """استهلاك جزء من رصيد مقدم في سند `credit_applied` (أو عكسه بقيمة سالبة)."""

    credit = models.ForeignKey(CustomerCredit, on_delete=models.PROTECT, related_name="uses")
    receipt = models.ForeignKey(
        CustomerReceipt, on_delete=models.PROTECT, related_name="credit_uses"
    )
    amount = models.BigIntegerField()
    sequence = models.BigIntegerField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ledger_customer_credit_use"
        ordering = ["sequence"]


class OpeningBalance(Document):
    """رصيد سابق من الدفتر الورقي لعميل أو مورد؛ لا مبيعات ولا مخزون. موافقة المالك."""

    customer = models.ForeignKey(
        "parties.Customer",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="opening_balances",
    )
    supplier = models.ForeignKey(
        "parties.Supplier",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="opening_balances",
    )
    amount = models.BigIntegerField()
    as_of = models.DateField()  # تاريخ البدء
    due_date = models.DateField(null=True, blank=True)  # إن غاب تبدأ الأعمار من تاريخ البدء
    note = models.CharField(max_length=300, blank=True)

    class Meta(Document.Meta):
        db_table = "ledger_opening_balance"
