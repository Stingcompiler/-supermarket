"""أدوات المعاملة الواحدة: التسلسل، الترقيم، التكرار، التدقيق. تُستدعى من داخل atomic فقط."""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.db.models import F

from backend.core import runtime
from backend.core.models import AuditEvent, IdempotencyRecord, Sequence

from .exceptions import IdempotencyConflict

GLOBAL = "global"


def next_sequence(scope: str = GLOBAL) -> int:
    Sequence.objects.get_or_create(scope=scope)
    Sequence.objects.filter(scope=scope).update(last=F("last") + 1)
    return Sequence.objects.values_list("last", flat=True).get(scope=scope)


def next_number(prefix: str) -> str:
    return f"{prefix}-{next_sequence(prefix):06d}"


def _canonical(payload: Any) -> str:
    def default(o):
        if isinstance(o, uuid.UUID):
            return str(o)
        if hasattr(o, "isoformat"):
            return o.isoformat()
        if hasattr(o, "pk"):
            return str(o.pk)
        raise TypeError(type(o).__name__)

    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=default)


def payload_hash(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PostResult:
    document_id: uuid.UUID
    result: dict
    replayed: bool


# خطاف اختبار: يُستدعى قبل الالتزام إن ضُبط (لمحاكاة قتل العملية وسط المعاملة).
HOOKS: dict[str, Callable[[], None] | None] = {"before_commit": None}


def run_idempotent(key: str, kind: str, payload: Any, fn: Callable[[], tuple[uuid.UUID, dict]]):
    """ينفّذ `fn` مرة واحدة لكل مفتاح داخل معاملة واحدة.

    نفس المفتاح ونفس المحتوى → النتيجة المخزنة دون تنفيذ. محتوى مختلف → IdempotencyConflict.
    """
    if not key or len(key) > 128:
        raise ValueError("idempotency_key مطلوب (حتى 128 حرفاً)")
    digest = payload_hash(payload)
    with transaction.atomic():
        existing = IdempotencyRecord.objects.filter(key=key).first()
        if existing is not None:
            if existing.kind != kind or existing.payload_hash != digest:
                raise IdempotencyConflict(
                    "نفس مفتاح التكرار بمحتوى مختلف", key=key, kind=existing.kind
                )
            return PostResult(existing.document_id, existing.result, replayed=True)
        document_id, result = fn()
        IdempotencyRecord.objects.create(
            key=key, kind=kind, payload_hash=digest, document_id=document_id, result=result
        )
        hook = HOOKS.get("before_commit")
        if hook is not None:
            hook()
        return PostResult(document_id, result, replayed=False)


def audit(actor, action: str, target_type: str, target_id, payload: dict | None = None) -> None:
    AuditEvent.objects.create(
        sequence=next_sequence(),
        run_id=runtime.RUN_ID,
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        payload=payload or {},
    )
