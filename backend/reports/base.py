"""قالب التقرير الواحد (أمر العمل 6.6): تعريف، أعمدة بأنواعها، صفوف، إجماليات، ملاحظات.

كل تقرير قراءة فقط ولا يغيّر شيئاً. التعريف الموثّق لكل تقرير في `REPORTS.md`.
لا «صافي ربح» نهائي في أي تقرير.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from collections.abc import Callable
from dataclasses import dataclass, field

from django.utils import timezone

from backend.core import i18n

MAX_DAYS = 400
# أول محرف يجعل الخلية صيغة في برامج الجداول (حقن الصيغ)
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
MONEY, QTY, INT, TEXT, DATE, DATETIME = "money", "qty", "int", "text", "date", "datetime"


class ReportError(ValueError):
    pass


@dataclass(frozen=True)
class Column:
    key: str
    label: str  # عربي في الشيفرة؛ يُترجم بكتالوج الخادم
    kind: str = TEXT
    cost: bool = False  # يظهر فقط لمن يملك cost.view


@dataclass
class Params:
    date_from: dt.date
    date_to: dt.date
    show_cost: bool
    extra: dict = field(default_factory=dict)

    @property
    def start(self) -> dt.datetime:
        return timezone.make_aware(dt.datetime.combine(self.date_from, dt.time.min))

    @property
    def end(self) -> dt.datetime:
        """نهاية الفترة حصرية (بداية اليوم التالي)."""
        return timezone.make_aware(
            dt.datetime.combine(self.date_to + dt.timedelta(days=1), dt.time.min)
        )


@dataclass(frozen=True)
class Report:
    code: str
    title: str
    group: str
    perm: str
    columns: tuple[Column, ...]
    run: Callable[[Params], dict]
    period: bool = True  # تقارير اللحظة (الأرصدة) بلا فترة
    needs_cost: bool = False  # التقرير كله يحتاج cost.view

    def visible_columns(self, show_cost: bool) -> list[Column]:
        return [c for c in self.columns if show_cost or not c.cost]


def parse_params(query, show_cost: bool, today: dt.date | None = None) -> Params:
    today = today or timezone.localdate()

    def date(name: str, default: dt.date) -> dt.date:
        raw = query.get(name) or ""
        if not raw:
            return default
        try:
            return dt.date.fromisoformat(raw)
        except ValueError as exc:
            raise ReportError("تاريخ غير صالح؛ الصيغة YYYY-MM-DD") from exc

    date_to = date("to", today)
    date_from = date("from", date_to - dt.timedelta(days=29))
    if date_from > date_to:
        raise ReportError("بداية الفترة بعد نهايتها")
    if (date_to - date_from).days > MAX_DAYS:
        raise ReportError(f"أقصى فترة للتقرير {MAX_DAYS} يوماً")
    extra = {k: v for k, v in query.items() if k not in ("from", "to")}
    return Params(date_from, date_to, show_cost, extra)


def execute(report: Report, params: Params) -> dict:
    out = report.run(params)
    cols = report.visible_columns(params.show_cost)
    keys = {c.key for c in cols}
    rows = [{k: v for k, v in r.items() if k in keys or k.startswith("_")} for r in out["rows"]]
    totals = {k: v for k, v in (out.get("totals") or {}).items() if k in keys}
    return {
        "code": report.code,
        "title": report.title,
        "period": report.period,
        "from": params.date_from.isoformat() if report.period else None,
        "to": params.date_to.isoformat() if report.period else None,
        "generated_at": timezone.localtime().isoformat(),
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in cols],
        "rows": rows,
        "totals": totals,
        "notes": out.get("notes") or [],
    }


# ---------- CSV ----------


def safe_cell(value) -> str:
    """نص يبدأ بمحرف صيغة يُسبق بفاصلة عليا فلا يُنفَّذ في برامج الجداول."""
    text = "" if value is None else str(value)
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def _format(kind: str, value):
    if value is None:
        return ""
    if kind == QTY:
        return f"{value / 1000:.3f}"
    if kind in (MONEY, INT):
        return str(int(value))  # رقم خالص؛ السالب رقم لا نص
    if kind == DATETIME:
        try:
            return timezone.localtime(dt.datetime.fromisoformat(value)).strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return safe_cell(value)
    return safe_cell(value)


def to_csv(result: dict, lang: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    cols = result["columns"]
    w.writerow([safe_cell(i18n.translate(c["label"], lang)) for c in cols])
    for row in result["rows"]:
        w.writerow([_format(c["kind"], row.get(c["key"])) for c in cols])
    if result["totals"]:
        first = cols[0]["key"]
        label = i18n.translate("الإجمالي", lang)
        w.writerow(
            [
                label
                if c["key"] == first and c["key"] not in result["totals"]
                else _format(c["kind"], result["totals"].get(c["key"]))
                for c in cols
            ]
        )
    return "﻿" + buf.getvalue()  # BOM ليقرأ Excel العربية صحيحة


def milli_to_pounds(milli: int) -> int:
    """تكلفة بالألف → جنيه بتقريب نصف لأعلى (للعرض فقط)."""
    return (milli + 500) // 1000 if milli >= 0 else -((-milli + 500) // 1000)


def cost_of(cost_milli: int, base_qty_milli: int) -> int:
    """تكلفة كمية بالألف من الجنيه: (جنيه×1000 للوحدة) × (كمية×1000) ÷ 1000."""
    return cost_milli * base_qty_milli // 1000
