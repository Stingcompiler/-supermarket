from django.db import models

from backend.core.models import UUIDModel


class Customer(UUIDModel):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True)
    area = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=300, blank=True)
    credit_allowed = models.BooleanField(default=False)
    credit_limit = models.BigIntegerField(default=0)
    credit_days = models.PositiveSmallIntegerField(default=30)
    credit_suspended = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    # مشتقان من الدفتر؛ يُحدَّثان في أوامر الاعتماد ويُعاد بناؤهما بـrebuild_balances.
    receivable_balance = models.BigIntegerField(default=0)
    credit_balance = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "parties_customer"

    def __str__(self) -> str:
        return self.name


class Supplier(UUIDModel):
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=40, blank=True)
    note = models.CharField(max_length=300, blank=True)
    is_archived = models.BooleanField(default=False)
    # مشتق من دفتر المورد (PayableEntry في 3أ)؛ يُعاد بناؤه بـrebuild_balances
    payable_balance = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "parties_supplier"

    def __str__(self) -> str:
        return self.name
