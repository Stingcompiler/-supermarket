"""محرك التنبيهات: مقيِّمات نقية + طبقة حفظ بمفتاح حالة فريد.

- المقيِّم يعيد الحالات القائمة الآن (`Candidate`) دون أي كتابة؛ يُستعمل في وضع المدير كما هو.
- `sync_rule` يحفظ: ينشئ النشط الغائب (ويمنحه `announce_seq` مرة واحدة)، ويحدّث الموجود
  (`last_seen`, `seen_count`) دون إعلان جديد، ويحل آلياً ما زال سببه.
- الأحداث (فشل/اكتمال نسخة، فرق وردية، تجاوز سقف) تُسجَّل عبر `raise_event`.

لا يغيّر هذا الملف أي بيانات تجارية؛ يقرأها فقط.
"""

from __future__ import annotations

import datetime as dt
import logging
import shutil
from dataclasses import dataclass, field

from django.db import IntegrityError, transaction
from django.db.models import F, Max
from django.utils import timezone

from backend.accounts.models import RoleCode

from .models import AlertOccurrence, AlertRule, Level

log = logging.getLogger(__name__)

OWN, MGR, CSH, STK = RoleCode.OWNER, RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.STOCK

# الرمز: (الاسم، الدرجة، الأدوار المستلمة، المعاملات الافتراضية)
RULES: dict[str, tuple[str, str, list, dict]] = {
    "disk_low": (
        "امتلاء القرص — تعذّر حفظ البيع وشيك",
        Level.BLOCKING,
        [OWN, MGR, CSH],
        {"min_free_mb": 200},
    ),
    "credit_over_limit": ("تجاوز سقف دين عميل", Level.APPROVAL, [OWN, MGR], {}),
    # للمالك وحده: التفاصيل تكشف التكلفة
    "below_cost": ("بيع تحت التكلفة", Level.APPROVAL, [OWN], {}),
    "shift_variance": ("فرق في وردية", Level.APPROVAL, [OWN, MGR], {}),
    "low_stock": ("انخفاض المخزون", Level.FOLLOW_UP, [OWN, MGR, STK], {}),
    "debt_due": ("دين مستحق", Level.FOLLOW_UP, [OWN, MGR], {}),
    "backup_late": ("تأخر النسخ الاحتياطي", Level.FOLLOW_UP, [OWN, MGR], {"max_age_hours": 24}),
    "backup_failed": ("فشل نسخة احتياطية", Level.FOLLOW_UP, [OWN, MGR], {}),
    "backup_done": ("اكتملت نسخة احتياطية", Level.INFO, [], {}),
    "reader_data_age": ("بيانات وضع المدير ليست حية", Level.INFO, [OWN, MGR], {}),
}


@dataclass
class Candidate:
    rule: str
    subject_id: str
    reason: str
    title: str
    detail: dict = field(default_factory=dict)
    target_user_id: str | None = None


def ensure_rules() -> dict[str, AlertRule]:
    """يزرع القواعد الغائبة (آمن للتكرار) دون الكتابة فوق ما عدّله المالك."""
    existing = {r.code: r for r in AlertRule.objects.all()}
    for code, (name, level, roles, params) in RULES.items():
        if code not in existing:
            existing[code] = AlertRule.objects.create(
                code=code, name_ar=name, level=level, roles=list(roles), params=dict(params)
            )
    return existing


def rule_params(rules: dict[str, AlertRule], code: str) -> dict:
    return {**RULES[code][3], **(rules[code].params or {})}


# ---------------- المقيِّمات (قراءة فقط) ----------------


def eval_low_stock(product_ids=None) -> list[Candidate]:
    from backend.catalog.models import Product

    qs = Product.objects.filter(is_active=True, reorder_level_milli__gt=0).select_related(
        "balance", "base_unit"
    )
    if product_ids is not None:
        qs = qs.filter(pk__in=list(product_ids))
    out = []
    for p in qs:
        qty = p.balance.qty_milli if hasattr(p, "balance") else 0
        if qty <= p.reorder_level_milli:
            out.append(
                Candidate(
                    "low_stock",
                    str(p.id),
                    "below_reorder",
                    p.name_ar,
                    {
                        "qty_milli": qty,
                        "reorder_level_milli": p.reorder_level_milli,
                        "unit": p.base_unit.name_ar,
                        "product_id": str(p.id),
                    },
                )
            )
    return out


def eval_debt_due(today: dt.date | None = None) -> list[Candidate]:
    from backend.ledger.aging import customer_aging
    from backend.parties.models import Customer

    aging = customer_aging(as_of=today)["customers"]
    overdue = {
        cid: sum(v for k, v in row.items() if k not in ("not_due", "total"))
        for cid, row in aging.items()
    }
    overdue = {cid: amt for cid, amt in overdue.items() if amt > 0}
    names = dict(Customer.objects.filter(pk__in=overdue).values_list("id", "name"))
    return [
        Candidate(
            "debt_due",
            str(cid),
            "overdue",
            names.get(cid, ""),
            {"overdue": amt, "customer_id": str(cid)},
        )
        for cid, amt in overdue.items()
    ]


def eval_backup_late(now=None, max_age_hours: int = 24) -> list[Candidate]:
    from backend.backup.models import BackupArtifact
    from backend.core.models import Store

    store = Store.objects.first()
    if store is None or not store.setup_completed:
        return []
    now = now or timezone.now()
    last = BackupArtifact.objects.order_by("-created_at").first()
    since = last.created_at if last else store.created_at
    if now - since <= dt.timedelta(hours=max_age_hours):
        return []
    return [
        Candidate(
            "backup_late",
            "",
            "stale",
            "",
            {
                "last_backup_at": last.created_at.isoformat() if last else None,
                "hours": int((now - since).total_seconds() // 3600),
            },
        )
    ]


def disk_free_bytes() -> int:
    from backend.platform import paths

    return shutil.disk_usage(paths.data_dir()).free


def eval_disk_low(min_free_mb: int = 200, free_bytes: int | None = None) -> list[Candidate]:
    free = disk_free_bytes() if free_bytes is None else free_bytes
    if free >= min_free_mb * 1024 * 1024:
        return []
    return [Candidate("disk_low", "", "low", "", {"free_mb": free // (1024 * 1024)})]


# ---------------- الحفظ ----------------


def _next_announce_seq() -> int:
    return (AlertOccurrence.objects.aggregate(m=Max("announce_seq"))["m"] or 0) + 1


def _upsert(rule: AlertRule, c: Candidate, now) -> tuple[AlertOccurrence, bool]:
    """النشط لنفس المفتاح يُحدَّث؛ الغائب يُنشأ. يعيد (occurrence, created)."""
    for _attempt in range(2):
        try:
            with transaction.atomic():
                occ = AlertOccurrence.objects.filter(
                    rule=rule, subject_id=c.subject_id, reason=c.reason, resolved_at__isnull=True
                ).first()
                if occ is not None:
                    AlertOccurrence.objects.filter(pk=occ.pk).update(
                        last_seen=now, seen_count=F("seen_count") + 1, detail=c.detail
                    )
                    return occ, False
                occ = AlertOccurrence.objects.create(
                    rule=rule,
                    subject_id=c.subject_id,
                    reason=c.reason,
                    level=rule.level,
                    title=c.title or rule.name_ar,
                    detail=c.detail,
                    target_user_id=c.target_user_id,
                    announce_seq=_next_announce_seq(),
                    first_seen=now,
                    last_seen=now,
                )
                return occ, True
        except IntegrityError:  # سباق نادر على نفس المفتاح: أعد القراءة
            continue
    raise RuntimeError("تعذّر حفظ التنبيه")


def sync_rule(code: str, candidates: list[Candidate], now=None, *, scope_subjects=None) -> dict:
    """يطابق الحالات القائمة لقاعدة شرطية مع النشط المحفوظ.

    `scope_subjects`: عند فحص جزئي (أصناف بعينها بعد حركة) لا يُحل إلا ما في النطاق.
    """
    now = now or timezone.now()
    rules = ensure_rules()
    rule = rules[code]
    created = 0
    if not rule.enabled:
        candidates = []
    keys = set()
    for c in candidates:
        _occ, new = _upsert(rule, c, now)
        created += int(new)
        keys.add((c.subject_id, c.reason))
    resolved = 0
    active = AlertOccurrence.objects.filter(rule=rule, resolved_at__isnull=True)
    if scope_subjects is not None:
        active = active.filter(subject_id__in=[str(s) for s in scope_subjects])
    for occ in active:
        if (occ.subject_id, occ.reason) not in keys:
            occ.resolved_at = now
            occ.resolution = "auto"
            occ.save(update_fields=["resolved_at", "resolution"])
            resolved += 1
    return {"created": created, "resolved": resolved, "active": len(keys)}


def raise_event(
    c: Candidate, now=None, *, resolved: bool = False, resolved_by=None, note: str = ""
) -> AlertOccurrence | None:
    """تنبيه حدثي (له مفتاح فريد بطبيعته). `resolved=True` يسجله منتهياً مع إعلانه مرة."""
    now = now or timezone.now()
    rule = ensure_rules()[c.rule]
    if not rule.enabled:
        return None
    occ, created = _upsert(rule, c, now)
    if resolved and created:
        occ.resolved_at = now
        occ.resolution = "event"
        occ.resolved_by = resolved_by
        occ.resolution_note = note[:300]
        occ.save(update_fields=["resolved_at", "resolution", "resolved_by", "resolution_note"])
    return occ


def resolve(
    code: str,
    subject_id: str = "",
    reason: str | None = None,
    now=None,
    resolution: str = "auto",
    by=None,
    note: str = "",
) -> int:
    qs = AlertOccurrence.objects.filter(
        rule_id=code, subject_id=subject_id, resolved_at__isnull=True
    )
    if reason is not None:
        qs = qs.filter(reason=reason)
    return qs.update(
        resolved_at=now or timezone.now(),
        resolution=resolution,
        resolved_by=by,
        resolution_note=note[:300],
    )


# ---------------- الدورة الكاملة ----------------


def run_cycle(now=None, *, free_bytes: int | None = None) -> dict:
    """فحص كل القواعد الشرطية مرة. يُستدعى من الخيط الدوري ومن الفحص التعويضي عند البدء."""
    now = now or timezone.now()
    rules = ensure_rules()
    out = {}
    out["low_stock"] = sync_rule("low_stock", eval_low_stock(), now)
    out["debt_due"] = sync_rule("debt_due", eval_debt_due(timezone.localdate(now)), now)
    out["backup_late"] = sync_rule(
        "backup_late",
        eval_backup_late(now, int(rule_params(rules, "backup_late")["max_age_hours"])),
        now,
    )
    out["disk_low"] = sync_rule(
        "disk_low",
        eval_disk_low(int(rule_params(rules, "disk_low")["min_free_mb"]), free_bytes),
        now,
    )
    return out


def evaluate_readonly(now=None) -> list[Candidate]:
    """وضع المدير: الحالات المشتقة من النسخة دون أي كتابة."""
    from backend.core import runtime

    now = now or timezone.now()
    out = eval_low_stock() + eval_debt_due(timezone.localdate(now))
    info = runtime.reader_info() or {}
    out.append(
        Candidate(
            "reader_data_age",
            info.get("backup_id", ""),
            "snapshot",
            "",
            {"data_as_of": info.get("data_as_of")},
        )
    )
    return out


# ---------------- خطافات الأحداث (تُستدعى من طبقة API بعد نجاح الاعتماد) ----------------


def _safe(fn):
    """التنبيه لا يُفشل العملية التجارية أبداً؛ أي خطأ يُسجَّل فقط."""

    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            log.exception("alert hook %s failed", fn.__name__)
            return None

    wrapper.__name__ = fn.__name__
    return wrapper


@_safe
def on_backup_job(job) -> None:
    from backend.backup.models import JobStatus

    dest_key = job.destination_volume_id or "local"
    if job.status == JobStatus.SUCCEEDED:
        resolve("backup_failed", dest_key, note="نجحت نسخة لاحقة")
        sync_rule("backup_late", [])
        raise_event(
            Candidate(
                "backup_done",
                str(job.id),
                "done",
                "",
                {"destination": job.destination_dir, "job_id": str(job.id)},
                target_user_id=str(job.started_by_id) if job.started_by_id else None,
            ),
            resolved=True,
        )
    elif job.status == JobStatus.FAILED:
        raise_event(
            Candidate(
                "backup_failed",
                dest_key,
                "failed",
                "",
                {"destination": job.destination_dir, "error": job.error, "job_id": str(job.id)},
                target_user_id=str(job.started_by_id) if job.started_by_id else None,
            )
        )


@_safe
def on_shift_closed(shift) -> None:
    close = shift.close
    if close.difference == 0:
        return
    raise_event(
        Candidate(
            "shift_variance",
            str(shift.id),
            "variance",
            shift.number,
            {
                "shift_id": str(shift.id),
                "difference": close.difference,
                "reason": close.reason,
                "expected": close.expected_cash,
                "counted": close.counted_cash,
            },
            target_user_id=str(close.closed_by_id),
        )
    )


def below_cost_lines(sale) -> list[tuple]:
    """بنود بيعت بأقل من تكلفتها وقت الاعتماد بعد حصتها من خصم الفاتورة: (البند، الخسارة).

    التكلفة صفر تعني غير معروفة. ما دون جنيه كامل فرق تقريب لا خسارة.
    """
    out = []
    if sale.subtotal <= 0:
        return out
    for ln in sale.lines.select_related("product"):
        if ln.cost_milli <= 0:
            continue
        # بلا كسور: التكلفة × الكمية بالمليون، والصافي بعد توزيع الخصم على الإجمالي قبل الخصم
        cost = ln.cost_milli * ln.base_qty_milli * sale.subtotal
        net = ln.total * (sale.subtotal - sale.discount) * 1_000_000
        loss = (cost - net) // (1_000_000 * sale.subtotal)
        if loss >= 1:
            out.append((ln, loss))
    return out


@_safe
def on_sale_below_cost(sale) -> None:
    """تنبيه واحد نشط لكل صنف: تكرار البيع يحدّثه ولا يكرر الصوت حتى يراجعه المالك."""
    for ln, loss in below_cost_lines(sale):
        raise_event(
            Candidate(
                "below_cost",
                str(ln.product_id),
                "sold",
                ln.product.name_ar,
                {
                    "sale_id": str(sale.id),
                    "number": sale.number,
                    "product_id": str(ln.product_id),
                    "loss": loss,
                },
            )
        )


@_safe
def on_sale_posted(sale, result: dict, actor) -> None:
    if result.get("approved_by"):
        from backend.accounts.models import User

        approver = User.objects.filter(pk=result["approved_by"]).first()
        raise_event(
            Candidate(
                "credit_over_limit",
                str(sale.id),
                "approved",
                sale.customer.name if sale.customer_id else "",
                {
                    "sale_id": str(sale.id),
                    "number": sale.number,
                    "debt_after": result.get("debt_after"),
                    "credit_limit": result.get("credit_limit"),
                    "approved_by": approver.display_name if approver else "",
                    "reason": result.get("approval_reason", ""),
                },
                target_user_id=str(actor.id),
            ),
            resolved=True,
            resolved_by=approver,
            note="اعتُمد التجاوز عند البيع",
        )
    product_ids = [ln.product_id for ln in sale.lines.all()]
    sync_rule("low_stock", eval_low_stock(product_ids), scope_subjects=product_ids)


@_safe
def on_stock_changed(product_ids) -> None:
    product_ids = list(product_ids)
    sync_rule("low_stock", eval_low_stock(product_ids), scope_subjects=product_ids)


def stock_mark() -> int:
    """آخر تسلسل حركة مخزون قبل اعتماد؛ بعده يُفحص ما تحرك فقط."""
    from backend.inventory.models import StockMovement

    return StockMovement.objects.aggregate(m=Max("sequence"))["m"] or 0


@_safe
def on_stock_moved_after(mark: int) -> None:
    from backend.inventory.models import StockMovement

    ids = set(StockMovement.objects.filter(sequence__gt=mark).values_list("product_id", flat=True))
    if ids:
        on_stock_changed(ids)
