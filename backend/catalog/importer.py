"""استيراد الأصناف والأرصدة الافتتاحية من CSV. النص غير موثوق: يُتحقق من كل خلية.

المعاينة لا تكتب شيئاً. التنفيذ يعيد التحقق في الخادم ثم يستورد الصالح فقط في معاملة واحدة،
والرصيد الافتتاحي عبر أمر الاعتماد القائم `post_opening_stock`.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

COLUMNS = [
    "sku",
    "name_ar",
    "name_en",
    "unit",
    "sale_price",
    "is_weighed",
    "barcode",
    "category",
    "opening_qty",
    "opening_cost",
    "reorder_level",
]
REQUIRED = {"sku", "name_ar", "unit", "sale_price"}
MAX_ROWS = 5000
MAX_BYTES = 2 * 1024 * 1024
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
EASTERN = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


@dataclass
class Row:
    line: int
    data: dict
    status: str = "valid"  # valid | error | duplicate
    errors: list[str] = field(default_factory=list)
    parsed: dict = field(default_factory=dict)


def _int(value: str, label: str, errors: list[str], minimum: int = 0) -> int | None:
    text = value.translate(EASTERN).replace(",", "").strip()
    if not text:
        return 0
    if not text.isdigit():
        errors.append(f"{label}: عدد صحيح بالجنيه بلا كسور")
        return None
    n = int(text)
    if n < minimum:
        errors.append(f"{label}: لا يقل عن {minimum}")
        return None
    return n


def _milli(value: str, label: str, errors: list[str]) -> int | None:
    text = value.translate(EASTERN).replace(",", "").strip()
    if not text:
        return 0
    whole, _, frac = text.partition(".")
    if not whole.isdigit() or (frac and (not frac.isdigit() or len(frac) > 3)):
        errors.append(f"{label}: رقم بثلاث خانات عشرية على الأكثر")
        return None
    return int(whole) * 1000 + int(frac.ljust(3, "0") or 0)


def parse(text: str) -> tuple[list[Row], list[str]]:
    """يعيد (الصفوف، أخطاء عامة). لا يلمس القاعدة إلا للقراءة (التكرار مع الموجود)."""
    from backend.catalog.models import Barcode, Product

    if len(text.encode("utf-8")) > MAX_BYTES:
        return [], ["الملف أكبر من 2 ميغابايت"]
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = REQUIRED - set(header)
    if missing:
        return [], [f"أعمدة مطلوبة ناقصة: {', '.join(sorted(missing))}"]
    unknown = set(header) - set(COLUMNS)
    general = [f"أعمدة غير معروفة ستُتجاهل: {', '.join(sorted(unknown))}"] if unknown else []

    rows: list[Row] = []
    seen_sku: dict[str, int] = {}
    seen_bc: dict[str, int] = {}
    existing_sku = set(Product.objects.values_list("sku", flat=True))
    existing_bc = set(Barcode.objects.values_list("code", flat=True))
    for i, raw in enumerate(reader, start=2):
        if i - 1 > MAX_ROWS:
            general.append(f"تُجوهلت الصفوف بعد {MAX_ROWS}")
            break
        data = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        row = Row(line=i, data=data)
        e = row.errors
        for col in ("sku", "name_ar", "name_en", "unit", "barcode", "category"):
            if data.get(col, "").startswith(FORMULA_PREFIXES):
                e.append(f"{col}: قيمة تبدأ برمز صيغة (= + - @) مرفوضة")
        for col in ("sku", "name_ar", "unit"):
            if not data.get(col):
                e.append(f"{col}: مطلوب")
        if len(data.get("sku", "")) > 40 or len(data.get("name_ar", "")) > 160:
            e.append("الكود أو الاسم أطول من المسموح")
        weighed = data.get("is_weighed", "").lower() in ("1", "true", "yes", "نعم", "y")
        price = _int(data.get("sale_price", ""), "sale_price", e, minimum=1)
        qty = _milli(data.get("opening_qty", ""), "opening_qty", e)
        cost = _int(data.get("opening_cost", ""), "opening_cost", e)
        reorder = _milli(data.get("reorder_level", ""), "reorder_level", e)
        if qty and not weighed and qty % 1000:
            e.append("opening_qty: الصنف غير الموزون يقبل أعداداً صحيحة")
        sku = data.get("sku", "")
        bc = data.get("barcode", "")
        if not e:
            if sku in existing_sku:
                row.status, e = "duplicate", e + ["الكود موجود في الأصناف الحالية"]
            elif sku in seen_sku:
                row.status, e = "duplicate", e + [f"الكود مكرر في الملف (السطر {seen_sku[sku]})"]
            elif bc and bc in existing_bc:
                row.status, e = "duplicate", e + ["الباركود مسجّل لصنف حالي"]
            elif bc and bc in seen_bc:
                row.status, e = "duplicate", e + [f"الباركود مكرر في الملف (السطر {seen_bc[bc]})"]
        row.errors = e
        if e and row.status == "valid":
            row.status = "error"
        if row.status == "valid":
            seen_sku[sku] = i
            if bc:
                seen_bc[bc] = i
            row.parsed = {
                "sku": sku,
                "name_ar": data["name_ar"],
                "name_en": data.get("name_en", ""),
                "unit": data["unit"],
                "sale_price": price,
                "is_weighed": weighed,
                "barcode": bc,
                "category": data.get("category", ""),
                "opening_qty_milli": qty or 0,
                "opening_cost_milli": (cost or 0) * 1000,
                "reorder_level_milli": reorder or 0,
            }
        rows.append(row)
    if not rows and not general:
        general.append("الملف بلا صفوف")
    return rows, general


def commit(rows: list[Row], actor, import_id: str) -> list[str]:
    """يستورد الصفوف الصالحة في معاملة واحدة؛ يعيد أكواد الأصناف المنشأة."""
    from django.db import transaction

    from backend.catalog.models import Barcode, Category, Product, Unit
    from backend.services import posting

    created: list[str] = []
    with transaction.atomic():
        for row in rows:
            if row.status != "valid":
                continue
            d = row.parsed
            unit, _ = Unit.objects.get_or_create(
                code=("u-" + d["unit"])[:16], defaults={"name_ar": d["unit"][:40]}
            )
            category = None
            if d["category"]:
                category, _ = Category.objects.get_or_create(name_ar=d["category"][:80])
            product = Product.objects.create(
                sku=d["sku"],
                name_ar=d["name_ar"],
                name_en=d["name_en"],
                base_unit=unit,
                sale_price=d["sale_price"],
                is_weighed=d["is_weighed"],
                category=category,
                reorder_level_milli=d["reorder_level_milli"],
            )
            if d["barcode"]:
                Barcode.objects.create(code=d["barcode"], product=product)
            if d["opening_qty_milli"]:
                posting.post_opening_stock(
                    actor,
                    product.id,
                    d["opening_qty_milli"],
                    d["opening_cost_milli"],
                    f"import:{import_id}:{row.line}",
                )
            created.append(d["sku"])
    return created


def template() -> str:
    return (
        ",".join(COLUMNS)
        + "\n"
        + "SUG1,سكر كنانة 1 كجم,Kenana sugar 1kg,عبوة,1500,0,6251234567890,سكريات,20,1000,5\n"
        + "LEN,عدس أحمر,Red lentils,كجم,2400,1,,بقوليات,12.5,1900,3\n"
    )
