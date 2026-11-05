"""سياسة الاحتفاظ بالنسخ (أمر العمل 7.2): 7 يومية + 4 أسبوعية + 3 شهرية، قابلة للتهيئة.

القاعدة التي لا تُكسر: **لا تُحذف آخر نسخة سليمة أبداً.** قبل حذف أي ملف نتحقق بالبصمة أن
نسخة واحدة على الأقل مما سيُحتفظ به سليمة فعلاً؛ إن لم تُوجد، لا يُحذف شيء.

التصنيف (GFS): الأحدث دائماً محفوظة؛ ثم أحدث نسخة في كل يوم من آخر N أيام لها نسخ، وأحدث
نسخة في كل أسبوع ISO من آخر N أسابيع، وأحدث نسخة في كل شهر من آخر N أشهر. ما عدا ذلك يُحذف.
تُطبَّق لكل وجهة على حدة (المجلد المحلي، كل فلاشة) بعد كل نسخة ناجحة فيها.
"""

from __future__ import annotations

import hashlib
import logging
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from django.utils import timezone

from .errors import CorruptArchiveError
from .manifest import Manifest
from .models import BackupArtifact
from .restore import _ZIP_ERRORS

log = logging.getLogger(__name__)

DEFAULT_POLICY = {"daily": 7, "weekly": 4, "monthly": 3}
MAX_KEEP = 365


@dataclass(frozen=True)
class Policy:
    daily: int = 7
    weekly: int = 4
    monthly: int = 3

    @classmethod
    def from_mapping(cls, raw) -> Policy:
        values = {}
        for name in ("daily", "weekly", "monthly"):
            v = (raw or {}).get(name, DEFAULT_POLICY[name]) if isinstance(raw, dict) else None
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_KEEP:
                v = DEFAULT_POLICY[name]
            values[name] = v
        return cls(**values)


def from_settings() -> Policy:
    from backend.core import store_settings

    return Policy.from_mapping(store_settings.load().get("backup_retention"))


def plan(items: list[tuple[str, datetime]], policy: Policy) -> tuple[list[str], list[str]]:
    """يعيد (keep, delete) بالمعرّفات. نقي: لا يلمس القرص ولا القاعدة.

    `items`: (معرّف، وقت الإنشاء بمنطقة زمنية). الأحدث محفوظة دائماً ولو كانت السياسة أصفاراً.
    """
    ordered = sorted(items, key=lambda it: it[1], reverse=True)
    keep: set[str] = set()
    if ordered:
        keep.add(ordered[0][0])

    def pick(bucket_of, limit: int) -> None:
        seen: list = []
        for ident, at in ordered:
            local = timezone.localtime(at) if timezone.is_aware(at) else at
            b = bucket_of(local)
            if b in seen:
                continue  # الأحدث في هذا الدلو محفوظة مسبقاً
            if len(seen) >= limit:
                break
            seen.append(b)
            keep.add(ident)

    pick(lambda d: d.date(), policy.daily)
    pick(lambda d: d.isocalendar()[:2], policy.weekly)
    pick(lambda d: (d.year, d.month), policy.monthly)
    delete = [ident for ident, _ in ordered if ident not in keep]
    return [ident for ident, _ in ordered if ident in keep], delete


def verify_archive(path: Path, expected_sha256: str) -> bool:
    """سلامة ملف نسخة على القرص: بنية الأرشيف، وmanifest صالح يطابق المسجَّل، وبصمة الحمولة.

    manifest تالف (nonce أو ملح مثلاً) يجعل النسخة غير قابلة للفك ولو سلمت الحمولة، فلا تُعدّ سليمة.
    """
    try:
        with zipfile.ZipFile(path) as zf:
            if sorted(zf.namelist()) != ["manifest.json", "payload.bin"]:
                return False
            manifest = Manifest.from_json(zf.read("manifest.json"))
            if manifest.payload_sha256 != expected_sha256:
                return False
            if zf.getinfo("payload.bin").file_size != manifest.payload_size:
                return False
            h = hashlib.sha256()
            with zf.open("payload.bin") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
        return h.hexdigest() == expected_sha256
    except (*_ZIP_ERRORS, KeyError, CorruptArchiveError):  # تلف بنية ZIP بكل صوره (5-S4)
        return False


def apply(dest_dir: Path | str, policy: Policy | None = None, now=None) -> dict:
    """يطبّق السياسة على وجهة واحدة. يعيد ملخصاً دقيقاً ولا يرفع استثناءً على فشل حذف ملف."""
    policy = policy or from_settings()
    now = now or timezone.now()
    dest = str(dest_dir)
    arts = list(
        BackupArtifact.objects.filter(job__destination_dir=dest, deleted_at__isnull=True)
        .select_related("job")
        .order_by("-created_at")
    )
    present = [a for a in arts if Path(a.path).is_file()]
    keep_ids, delete_ids = plan([(str(a.id), a.created_at) for a in present], policy)
    by_id = {str(a.id): a for a in present}
    summary = {
        "destination": dest,
        "policy": policy.__dict__,
        "considered": len(present),
        "missing": len(arts) - len(present),
        "kept": len(keep_ids),
        "deleted": 0,
        "failed": 0,
        "skipped": "",
        "protected": "",
    }
    if not delete_ids:
        return summary

    # لا حذف قبل التأكد أن نسخة محفوظة واحدة على الأقل سليمة فعلاً
    verified_good = any(verify_archive(Path(by_id[i].path), by_id[i].sha256) for i in keep_ids)
    if not verified_good:
        summary["skipped"] = "no_verified_keep"
        log.warning("retention skipped for %s: no verified intact backup among kept", dest)
        return summary

    # أحدث نسخة سليمة على الإطلاق لا تُحذف ولو أخرجتها الخطة (حين تكون الأحدث منها تالفة)
    for art in present:  # الأحدث أولاً
        if verify_archive(Path(art.path), art.sha256):
            ident = str(art.id)
            if ident in delete_ids:
                delete_ids.remove(ident)
                keep_ids.append(ident)
                summary["kept"] += 1
                summary["protected"] = ident
                log.warning("retention kept newest intact backup %s outside the plan", art.path)
            break

    for ident in delete_ids:
        art = by_id[ident]
        try:
            Path(art.path).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            summary["failed"] += 1
            log.warning("retention could not delete %s: %s", art.path, exc)
            continue
        art.deleted_at = now
        art.save(update_fields=["deleted_at"])
        summary["deleted"] += 1
    return summary


def apply_after_backup(artifact: BackupArtifact) -> dict | None:
    """بعد نسخة ناجحة في وجهة: تطبيق السياسة على تلك الوجهة فقط. أي خطأ يُسجَّل ولا يُفشل النسخة."""
    try:
        return apply(artifact.job.destination_dir)
    except Exception:  # noqa: BLE001
        log.exception("retention failed after backup %s", artifact.id)
        return None
