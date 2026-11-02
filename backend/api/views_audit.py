import datetime as dt

from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.core.models import AuditEvent

from . import permissions as P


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
            qs = qs.filter(sequence__lt=int(params["before"]))
        rows = list(qs[:100])
        return Response(
            {
                "results": [
                    {
                        "sequence": e.sequence,
                        "at": e.created_at.isoformat(),
                        "actor": e.actor.display_name if e.actor else "",
                        "actor_id": str(e.actor_id) if e.actor_id else None,
                        "action": e.action,
                        "target_type": e.target_type,
                        "target_id": str(e.target_id) if e.target_id else None,
                        "payload": e.payload,
                    }
                    for e in rows
                ],
                "next_before": rows[-1].sequence if len(rows) == 100 else None,
            }
        )
