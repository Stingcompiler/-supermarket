"""تدقيق الإجراءات الإدارية من API (عبر مساعد النواة نفسه، دون تعديله)."""

from django.db import transaction

from backend.services._tx import audit


def record(
    actor, action: str, target_type: str, target_id=None, payload: dict | None = None
) -> None:
    with transaction.atomic():
        audit(actor, action, target_type, target_id, payload or {})
