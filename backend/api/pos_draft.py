"""السلة الجارية والفواتير المعلّقة محفوظة على القرص: انقطاع الكهرباء لا يضيعها.

مسودة عرض لا مستند تجاري: لا تمس مخزوناً ولا رصيداً، ولا تُحفظ فيها أسعار؛ الأصناف والعملاء
يُقرأون من جديد عند الاسترجاع. البيع نفسه يبقى أمر الاعتماد في `services/posting.py` وحده.

قبل كل اعتماد يُسجَّل معرّف السلة ومفتاحها (`mark_posting`): إن انقطعت الكهرباء بعد حفظ الفاتورة
وقبل أن تعرف الشاشة، لا تُسترجع السلة نفسها فتُباع مرتين.
"""

import uuid

from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.core.models import IdempotencyRecord
from backend.parties.models import Customer
from backend.sales.models import PosDraft, Sale

from . import permissions as P

MAX_HELD = 50
MAX_LINES = 500
ROW = 1


class DraftLineSerializer(serializers.Serializer):
    product_id = serializers.UUIDField()
    product_unit_id = serializers.UUIDField(required=False, allow_null=True)
    qty_milli = serializers.IntegerField(min_value=1, max_value=10**12)


class DraftCartSerializer(serializers.Serializer):
    id = serializers.CharField(max_length=64)
    at = serializers.CharField(max_length=40, required=False, allow_blank=True)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    discount = serializers.CharField(max_length=20, required=False, allow_blank=True)
    lines = DraftLineSerializer(many=True, max_length=MAX_LINES, allow_empty=False)


class DraftSerializer(serializers.Serializer):
    cart = DraftCartSerializer(required=False, allow_null=True)
    held = DraftCartSerializer(many=True, max_length=MAX_HELD, default=list)


def _plain(value):
    """للحفظ في JSON: المعرّفات نصوص."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return str(value) if isinstance(value, uuid.UUID) else value


def mark_posting(cart_id: str, key: str) -> None:
    PosDraft.objects.update_or_create(
        pk=ROW, defaults={"posting_cart_id": cart_id, "posting_key": key}
    )


def _completed_sale(draft: PosDraft, cart: dict | None) -> str | None:
    """رقم الفاتورة إن كانت هذه السلة قد اعتُمدت فعلاً."""
    if not cart or not draft.posting_key or cart["id"] != draft.posting_cart_id:
        return None
    done = IdempotencyRecord.objects.filter(key=draft.posting_key, kind="post_sale").first()
    sale = Sale.objects.filter(pk=done.document_id).first() if done else None
    return sale.number if sale else None


class PosDraftView(APIView):
    permission_classes = [P.perm("sale.post")]

    def get(self, request):
        from .views_store import _products_qs, customer_json, product_json

        draft = PosDraft.objects.filter(pk=ROW).first()
        payload = draft.payload if draft else {}
        cart, held = payload.get("cart"), payload.get("held") or []
        completed = _completed_sale(draft, cart) if draft else None
        if completed:
            cart = None
        carts = ([cart] if cart else []) + held
        products = {
            str(p.id): product_json(p)
            for p in _products_qs().filter(
                is_active=True, pk__in={ln["product_id"] for c in carts for ln in c["lines"]}
            )
        }
        customers = {
            str(c.id): customer_json(c)
            for c in Customer.objects.filter(
                is_archived=False, pk__in={c["customer_id"] for c in carts if c.get("customer_id")}
            )
        }
        dropped = 0

        def restore(c: dict) -> dict:
            nonlocal dropped
            lines = []
            for ln in c["lines"]:
                product, unit = products.get(ln["product_id"]), ln.get("product_unit_id")
                # صنف أُوقف أو وحدة أُلغيت منذ الحفظ: يُسقط البند ويُبلَّغ عنه، ولا يُستبدل
                if product is None or (unit and unit not in {u["id"] for u in product["units"]}):
                    dropped += 1
                    continue
                lines.append(
                    {"product": product, "product_unit_id": unit, "qty_milli": ln["qty_milli"]}
                )
            return {
                "id": c["id"],
                "at": c.get("at", ""),
                "discount": c.get("discount", ""),
                "customer": customers.get(c.get("customer_id")),
                "lines": lines,
            }

        restored = restore(cart) if cart else None
        restored_held = [restore(c) for c in held]
        return Response(
            {
                "cart": restored if restored and restored["lines"] else None,
                "held": [c for c in restored_held if c["lines"]],
                "dropped_lines": dropped,
                "completed_sale": completed,
            }
        )

    def put(self, request):
        ser = DraftSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        PosDraft.objects.update_or_create(
            pk=ROW, defaults={"payload": _plain(ser.validated_data), "updated_by": request.user}
        )
        return Response({"ok": True})
