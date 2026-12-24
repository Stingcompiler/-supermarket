"""المصروفات والسحب من درج الوردية (N-006)."""

from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.models import RoleCode
from backend.cash.models import CashOut, Shift, ShiftStatus
from backend.services import posting

from . import permissions as P
from .common import idempotency_key


def cash_out_json(c: CashOut) -> dict:
    return {
        "id": str(c.id),
        "number": c.number,
        "status": c.status,
        "kind": c.kind,
        "amount": c.amount,
        "category": c.category,
        "reason": c.reason,
        "by": c.posted_by.display_name,
        "at": c.posted_at.isoformat(),
        "reversal_of": str(c.reversal_of_id) if c.reversal_of_id else None,
    }


class CashOutsView(APIView):
    permission_classes = [P.perm("cash.out", safe_allowed=P.READ_ALL)]

    def get(self, request):
        shift_id = request.query_params.get("shift")
        qs = CashOut.objects.select_related("posted_by")
        if shift_id:
            qs = qs.filter(shift_id=shift_id)
        return Response([cash_out_json(c) for c in qs.order_by("-sequence")[:100]])

    def post(self, request):
        shift = Shift.objects.filter(status=ShiftStatus.OPEN).first()
        if shift is None:
            return Response({"error": "shift_error", "detail": "لا وردية مفتوحة"}, status=422)
        d = request.data
        res = posting.post_cash_out(
            request.user,
            shift.id,
            str(d.get("kind", "")),
            d.get("amount"),
            str(d.get("reason", "")),
            idempotency_key(request),
            category=str(d.get("category", "")),
        )
        result = dict(res.result)
        if request.user.role_id == RoleCode.CASHIER:
            result.pop("drawer_after", None)  # هو النقد المتوقع بعينه؛ يُعرف بعد العدّ
        return Response(
            {"result": result, "id": str(res.document_id), "replayed": res.replayed},
            status=200 if res.replayed else 201,
        )


class CashOutReverseView(APIView):
    permission_classes = [P.perm("cash.out")]

    def post(self, request, pk):
        res = posting.reverse_cash_out(
            request.user, pk, str(request.data.get("reason", "")), idempotency_key(request)
        )
        return Response({"result": res.result, "replayed": res.replayed})
