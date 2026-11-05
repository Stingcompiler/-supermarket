import datetime as dt

from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.permissions import has_perm
from backend.core.models import AuditEvent
from backend.ledger.models import OpeningBalance

from . import permissions as P

# إجراءات تكشف حمولتها المشتريات والتكلفة (أمر العمل 5: «المشتريات والتكلفة» للمدير بتفويض)
COST_ACTIONS = ("purchase", "purchase_return", "supplier_payment", "stock.opening")
# مفاتيح مالية في تلك الإجراءات؛ وأي مفتاح فيه «cost» في أي إجراء
COST_KEYS = {"total", "payable", "amount", "unit_cost"}


# الرصيد الافتتاحي للمورد مستحق شراء (كـ`payable` في `purchase.post`)؛ حمولته لا تذكر الطرف
SUPPLIER_OPENING_KEYS = {"amount", "balance_after"}


def visible_payload(
    action: str, payload: dict, show_cost: bool, supplier_opening: bool = False
) -> tuple[dict, bool]:
    """الحمولة كما يراها المستخدم: بلا تكلفة ولا مبالغ مشتريات لمن لا يملك `cost.view` (3-5).

    `supplier_opening`: حدث `opening_balance.post` لمورد (3-T1)؛ رصيد العميل الافتتاحي دين
    يراه المدير في التقارير فلا يُخفى.
    """
    if show_cost or not isinstance(payload, dict):
        return payload, False
    if supplier_opening:
        kept = {k: v for k, v in payload.items() if k not in SUPPLIER_OPENING_KEYS}
        return kept, len(kept) != len(payload)
    cost_action = action.startswith(COST_ACTIONS)
    kept = {
        k: v for k, v in payload.items() if "cost" not in k and not (cost_action and k in COST_KEYS)
    }
    return kept, len(kept) != len(payload)


class AuditView(APIView):
    """سجل العمليات بالترتيب بالتسلسل (لا بساعة الجهاز)، بتصفية المستخدم والإجراء والفترة."""

    permission_classes = [P.perm("audit.view")]

    def get(self, request):
        qs = AuditEvent.objects.select_related("actor").order_by("-sequence")
        params = request.query_params
        if params.get("actor"):
            qs = qs.filter(actor_id=params["actor"])
        if params.get("action"):
            qs = qs.filter(action__startswith=params["action"])
        for key, op in (("from", "gte"), ("to", "lt")):
            if params.get(key):
                try:
                    day = dt.date.fromisoformat(params[key])
                except ValueError:
                    return Response({"error": "invalid", "detail": "تاريخ غير صالح"}, status=422)
                if key == "to":
                    day += dt.timedelta(days=1)
                start = timezone.make_aware(dt.datetime.combine(day, dt.time.min))
                qs = qs.filter(**{f"created_at__{op}": start})
        if params.get("before"):
            try:
                before = int(params["before"])
            except ValueError:  # 3-U5
                return Response({"error": "invalid", "detail": "تسلسل غير صالح"}, status=400)
            qs = qs.filter(sequence__lt=before)
        rows = list(qs[:100])
        show_cost = has_perm(request.user, "cost.view")
        supplier_openings: set = set()
        if not show_cost:
            ids = [e.target_id for e in rows if e.action == "opening_balance.post" and e.target_id]
            supplier_openings = set(
                OpeningBalance.objects.filter(pk__in=ids, supplier__isnull=False).values_list(
                    "pk", flat=True
                )
            )
        results = []
        for e in rows:
            payload, hidden = visible_payload(
                e.action, e.payload, show_cost, e.target_id in supplier_openings
            )
            results.append(
                {
                    "sequence": e.sequence,
                    "at": e.created_at.isoformat(),
                    "actor": e.actor.display_name if e.actor else "",
                    "actor_id": str(e.actor_id) if e.actor_id else None,
                    "action": e.action,
                    "target_type": e.target_type,
                    "target_id": str(e.target_id) if e.target_id else None,
                    "payload": payload,
                    "cost_hidden": hidden,
                }
            )
        return Response(
            {
                "results": results,
                "next_before": rows[-1].sequence if len(rows) == 100 else None,
            }
        )
