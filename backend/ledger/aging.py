"""أعمار الدين من تاريخ الاستحقاق، مع فصل غير المستحق (أمر العمل 6.4)."""

import datetime as dt
from collections import defaultdict

from .models import ReceivableEntry

BUCKETS = ("not_due", "d1_30", "d31_60", "d61_90", "d90_plus")


def bucket_for(due_date: dt.date, as_of: dt.date) -> str:
    days = (as_of - due_date).days
    if days <= 0:
        return "not_due"
    if days <= 30:
        return "d1_30"
    if days <= 60:
        return "d31_60"
    if days <= 90:
        return "d61_90"
    return "d90_plus"


def customer_aging(as_of: dt.date | None = None, customer_id=None) -> dict:
    """{customer_id: {bucket: amount, total}} + total لكل الأعمدة. القيود الموجبة المفتوحة فقط."""
    as_of = as_of or dt.date.today()
    qs = ReceivableEntry.objects.filter(remaining__gt=0, reversed_by__isnull=True)
    if customer_id:
        qs = qs.filter(customer_id=customer_id)
    per: dict = defaultdict(lambda: {b: 0 for b in BUCKETS} | {"total": 0})
    totals = {b: 0 for b in BUCKETS} | {"total": 0}
    for entry in qs:
        b = bucket_for(entry.due_date, as_of)
        per[entry.customer_id][b] += entry.remaining
        per[entry.customer_id]["total"] += entry.remaining
        totals[b] += entry.remaining
        totals["total"] += entry.remaining
    return {"as_of": as_of.isoformat(), "customers": dict(per), "totals": totals}
