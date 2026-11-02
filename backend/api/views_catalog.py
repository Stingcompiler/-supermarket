"""الكتالوج: الفئات، تفاصيل الصنف وتعديله وأرشفته، الوحدات والباركود، تاريخ الأسعار،
إعدادات باركود الموازين. لا مستندات هنا: الأسعار تعريفات تُسجَّل في PriceHistory.
"""

from django.db import IntegrityError, transaction
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.permissions import has_perm
from backend.catalog.models import (
    Barcode,
    Category,
    PriceHistory,
    PriceSource,
    Product,
    ProductUnit,
    Unit,
)
from backend.core.models import Store
from backend.inventory.models import StockMovement

from . import permissions as P
from .audit import record
from .views_store import _products_qs, product_json


def category_json(c: Category) -> dict:
    return {
        "id": str(c.id),
        "name_ar": c.name_ar,
        "name_en": c.name_en,
        "is_active": c.is_active,
        "products": getattr(c, "n", None),
    }


class CategoriesView(APIView):
    permission_classes = [P.perm("catalog.manage", safe_allowed=P.READ_ALL)]

    def get(self, request):
        from django.db.models import Count

        qs = Category.objects.annotate(n=Count("products")).order_by("name_ar")
        return Response([category_json(c) for c in qs])

    def post(self, request):
        name = str(request.data.get("name_ar", "")).strip()
        if not name:
            return Response({"error": "invalid", "detail": "اسم الفئة مطلوب"}, status=422)
        try:
            c = Category.objects.create(
                name_ar=name[:80], name_en=str(request.data.get("name_en", ""))[:80]
            )
        except IntegrityError:
            return Response({"error": "exists", "detail": "الفئة موجودة"}, status=409)
        record(request.user, "catalog.category.create", "category", c.id, {"name": name})
        return Response(category_json(c), status=201)


def _unit_for(name: str) -> Unit:
    name = name.strip()
    unit, _ = Unit.objects.get_or_create(code=("u-" + name)[:16], defaults={"name_ar": name[:40]})
    return unit


class ProductDetailView(APIView):
    permission_classes = [P.perm("catalog.manage", safe_allowed=P.READ_ALL)]

    def get(self, request, pk):
        p = _products_qs().get(pk=pk)
        show_cost = has_perm(request.user, "cost.view")
        data = product_json(p, show_cost)
        data["scale_plu"] = p.scale_plu
        data["unit_barcodes"] = {
            str(u.id): [b.code for b in u.barcodes.all()] for u in p.units.all()
        }
        data["base_barcodes"] = [b.code for b in p.barcodes.filter(product_unit__isnull=True)]
        data["price_history"] = [
            {
                "at": h.changed_at.isoformat(),
                "unit": h.product_unit.unit.name_ar if h.product_unit else None,
                "old": h.old_price,
                "new": h.new_price,
                "source": h.source,
                "reason": h.reason,
                "by": h.changed_by.display_name,
            }
            for h in p.price_history.select_related("product_unit__unit", "changed_by")[:50]
        ]
        data["movements"] = [
            {
                "at": m.created_at.isoformat(),
                "kind": m.kind,
                "qty_milli": m.qty_milli,
                **({"cost_milli": m.cost_milli} if show_cost else {}),
                "sequence": m.sequence,
            }
            for m in StockMovement.objects.filter(product=p).order_by("-sequence")[:50]
        ]
        return Response(data)

    def patch(self, request, pk):
        p = Product.objects.get(pk=pk)
        changes: dict = {}
        with transaction.atomic():
            for field in ("name_ar", "name_en"):
                if field in request.data:
                    value = str(request.data[field]).strip()
                    if field == "name_ar" and not value:
                        return Response(
                            {"error": "invalid", "detail": "الاسم العربي إلزامي"}, status=422
                        )
                    setattr(p, field, value[:160])
                    changes[field] = value
            if "category_id" in request.data:
                p.category = (
                    Category.objects.get(pk=request.data["category_id"])
                    if request.data["category_id"]
                    else None
                )
                changes["category"] = str(p.category_id)
            if "is_active" in request.data:
                p.is_active = bool(request.data["is_active"])  # أرشفة لا حذف
                changes["is_active"] = p.is_active
            if "reorder_level_milli" in request.data:
                v = request.data["reorder_level_milli"]
                if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                    return Response(
                        {"error": "invalid", "detail": "حد إعادة الطلب عدد صحيح"}, status=422
                    )
                p.reorder_level_milli = v
                changes["reorder_level_milli"] = v
            if "scale_plu" in request.data:
                plu = str(request.data["scale_plu"] or "").strip() or None
                if plu and not plu.isdigit():
                    return Response(
                        {"error": "invalid", "detail": "رمز الميزان أرقام فقط"}, status=422
                    )
                if plu and Product.objects.filter(scale_plu=plu).exclude(pk=p.pk).exists():
                    return Response(
                        {"error": "exists", "detail": "رمز الميزان مستخدم لصنف آخر"}, status=409
                    )
                p.scale_plu = plu
                changes["scale_plu"] = plu
            if "sale_price" in request.data:
                price = request.data["sale_price"]
                if isinstance(price, bool) or not isinstance(price, int) or price < 1:
                    return Response(
                        {"error": "invalid", "detail": "السعر عدد صحيح موجب بالجنيه"}, status=422
                    )
                if price != p.sale_price:
                    PriceHistory.objects.create(
                        product=p,
                        old_price=p.sale_price,
                        new_price=price,
                        source=PriceSource.MANUAL,
                        reason=str(request.data.get("reason", ""))[:200],
                        changed_by=request.user,
                    )
                    changes["sale_price"] = [p.sale_price, price]
                    p.sale_price = price
            p.save()
            record(request.user, "catalog.product.update", "product", p.id, changes)
        return self.get(request, pk)


class ProductUnitsView(APIView):
    """وحدة بيع/شراء: كرتونة = 12 عبوة ← factor_milli = 12000."""

    permission_classes = [P.perm("catalog.manage")]

    def post(self, request, pk):
        p = Product.objects.get(pk=pk)
        name = str(request.data.get("unit_name", "")).strip()
        factor = request.data.get("factor_milli")
        price = request.data.get("sale_price")
        for v, label in ((factor, "المعامل"), (price, "السعر")):
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                return Response(
                    {"error": "invalid", "detail": f"{label} عدد صحيح موجب"}, status=422
                )
        if not name:
            return Response({"error": "invalid", "detail": "اسم الوحدة مطلوب"}, status=422)
        if not p.is_weighed and factor % 1000:
            return Response(
                {
                    "error": "invalid",
                    "detail": "الصنف غير الموزون يقبل معاملاً صحيحاً (مضاعفات 1000)",
                },
                status=422,
            )
        unit = _unit_for(name)
        if unit.code == p.base_unit_id:
            return Response({"error": "invalid", "detail": "هذه هي الوحدة الأساسية"}, status=422)
        try:
            with transaction.atomic():
                pu = ProductUnit.objects.create(
                    product=p, unit=unit, factor_milli=factor, sale_price=price
                )
                code = str(request.data.get("barcode", "")).strip()
                if code:
                    Barcode.objects.create(code=code, product=p, product_unit=pu)
        except IntegrityError:
            return Response(
                {"error": "exists", "detail": "الوحدة أو الباركود مسجّل بالفعل"}, status=409
            )
        record(
            request.user,
            "catalog.unit.create",
            "product",
            p.id,
            {"unit": name, "factor_milli": factor, "price": price},
        )
        return Response(product_json(_products_qs().get(pk=p.pk)), status=201)


class ProductUnitDetailView(APIView):
    permission_classes = [P.perm("catalog.manage")]

    def patch(self, request, pk, unit_id):
        pu = ProductUnit.objects.select_related("product").get(pk=unit_id, product_id=pk)
        price = request.data.get("sale_price")
        if isinstance(price, bool) or not isinstance(price, int) or price < 1:
            return Response({"error": "invalid", "detail": "السعر عدد صحيح موجب"}, status=422)
        with transaction.atomic():
            if price != pu.sale_price:
                PriceHistory.objects.create(
                    product=pu.product,
                    product_unit=pu,
                    old_price=pu.sale_price,
                    new_price=price,
                    source=PriceSource.MANUAL,
                    reason=str(request.data.get("reason", ""))[:200],
                    changed_by=request.user,
                )
                record(
                    request.user,
                    "catalog.unit.price",
                    "product",
                    pu.product_id,
                    {"unit": pu.unit.name_ar, "old": pu.sale_price, "new": price},
                )
                pu.sale_price = price
                pu.save(update_fields=["sale_price"])
        return Response(product_json(_products_qs().get(pk=pk)))


class BarcodesView(APIView):
    permission_classes = [P.perm("catalog.manage")]

    def post(self, request, pk):
        p = Product.objects.get(pk=pk)
        code = str(request.data.get("code", "")).strip()
        if not code or len(code) > 64:
            return Response({"error": "invalid", "detail": "الباركود مطلوب"}, status=422)
        unit = None
        if request.data.get("product_unit_id"):
            unit = ProductUnit.objects.get(pk=request.data["product_unit_id"], product=p)
        try:
            Barcode.objects.create(code=code, product=p, product_unit=unit)
        except IntegrityError:
            owner = Barcode.objects.select_related("product").get(code=code).product
            return Response(
                {"error": "exists", "detail": f"الباركود مسجّل للصنف: {owner.name_ar}"}, status=409
            )
        record(request.user, "catalog.barcode.add", "product", p.id, {"code": code})
        return Response(product_json(_products_qs().get(pk=p.pk)), status=201)

    def delete(self, request, pk):
        code = str(request.query_params.get("code", ""))
        deleted, _ = Barcode.objects.filter(code=code, product_id=pk).delete()
        if not deleted:
            return Response(
                {"error": "not_found", "detail": "الباركود غير موجود لهذا الصنف"}, status=404
            )
        record(request.user, "catalog.barcode.remove", "product", pk, {"code": code})
        return Response(product_json(_products_qs().get(pk=pk)))


class ScaleSettingsView(APIView):
    permission_classes = [P.perm("catalog.manage", safe_allowed=P.READ_ALL)]

    def get(self, request):
        s = Store.objects.get()
        return Response(
            {
                "prefixes": s.scale_prefixes,
                "plu_digits": s.scale_plu_digits,
                "mode": s.scale_value_mode,
            }
        )

    def put(self, request):
        s = Store.objects.get()
        prefixes = [
            p.strip() for p in str(request.data.get("prefixes", "")).split(",") if p.strip()
        ]
        if not prefixes or any(len(p) != 2 or not p.isdigit() for p in prefixes):
            return Response(
                {"error": "invalid", "detail": "البادئات خانتان رقميتان مفصولة بفواصل"}, status=422
            )
        digits = request.data.get("plu_digits", 5)
        if digits not in (4, 5, 6):
            return Response(
                {"error": "invalid", "detail": "خانات رمز الصنف 4 أو 5 أو 6"}, status=422
            )
        mode = request.data.get("mode", "weight")
        if mode not in ("weight", "price"):
            return Response({"error": "invalid", "detail": "الوضع وزن أو سعر"}, status=422)
        s.scale_prefixes, s.scale_plu_digits, s.scale_value_mode = ",".join(prefixes), digits, mode
        s.save(update_fields=["scale_prefixes", "scale_plu_digits", "scale_value_mode"])
        record(
            request.user,
            "catalog.scale.settings",
            "store",
            s.id,
            {"prefixes": s.scale_prefixes, "plu_digits": digits, "mode": mode},
        )
        return self.get(request)
