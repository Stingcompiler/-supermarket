"""مركز التنبيهات والأصوات (أمر العمل القسم 8)."""

from __future__ import annotations

import base64
import binascii

from django.db.models import Max, Q
from django.http import FileResponse, Http404
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.models import RoleCode
from backend.alerts import engine, sounds
from backend.alerts.models import (
    LEVEL_RANK,
    AlertOccurrence,
    AlertReadState,
    Level,
    SoundAsset,
)
from backend.core import runtime

from . import permissions as P
from .audit import record


def _visible(user):
    """ما يخص المستخدم: أدوار القاعدة أو هو المستهدف. المالك يرى الكل."""
    qs = AlertOccurrence.objects.select_related("rule", "resolved_by")
    if user.role_id == RoleCode.OWNER:
        return qs
    ids = [
        code for code, roles in engine.ensure_rules().items() if user.role_id in (roles.roles or [])
    ]
    return qs.filter(Q(rule_id__in=ids) | Q(target_user=user))


def _occ_json(o: AlertOccurrence, read_ids: set) -> dict:
    return {
        "id": str(o.id),
        "rule": o.rule_id,
        "rule_name": o.rule.name_ar,
        "level": o.level,
        "title": o.title,
        "detail": o.detail,
        "subject_id": o.subject_id,
        "first_seen": o.first_seen.isoformat(),
        "last_seen": o.last_seen.isoformat(),
        "seen_count": o.seen_count,
        "active": o.resolved_at is None,
        "resolved_at": o.resolved_at.isoformat() if o.resolved_at else None,
        "resolution": o.resolution,
        "resolved_by": o.resolved_by.display_name if o.resolved_by else "",
        "resolution_note": o.resolution_note,
        "read": o.id in read_ids,
        "from_backup": False,
    }


def _reader_items() -> list[dict]:
    out = []
    for c in engine.evaluate_readonly():
        name, level, _roles, _params = engine.RULES[c.rule]
        out.append(
            {
                "id": f"reader:{c.rule}:{c.subject_id}:{c.reason}",
                "rule": c.rule,
                "rule_name": name,
                "level": level,
                "title": c.title or name,
                "detail": c.detail,
                "subject_id": c.subject_id,
                "active": True,
                "read": False,
                "from_backup": True,
            }
        )
    return out


def _reads(user, occs) -> set:
    return set(
        AlertReadState.objects.filter(user=user, occurrence__in=occs).values_list(
            "occurrence_id", flat=True
        )
    )


class AlertFeedView(APIView):
    """يُستطلع دورياً. `after` مؤشر الإعلان: ما أُعلن بعده يُصدر صوتاً واحداً بأعلى درجة."""

    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        user = request.user
        if runtime.mode() == runtime.READER:
            items = _reader_items()
            return Response(
                {
                    "reader": True,
                    "cursor": 0,
                    "announce": None,
                    "active": len(items),
                    "unread": 0,
                    "blocking": [i for i in items if i["level"] == Level.BLOCKING],
                }
            )
        visible = _visible(user)
        active = visible.filter(resolved_at__isnull=True)
        read_ids = _reads(user, active)
        cursor = visible.aggregate(m=Max("announce_seq"))["m"] or 0
        raw_after = request.query_params.get("after")
        announce = None
        if raw_after not in (None, ""):
            try:
                after = int(raw_after)
            except ValueError:
                after = cursor
            fresh = list(visible.filter(announce_seq__gt=after))
            if fresh:
                top = max(fresh, key=lambda o: LEVEL_RANK[o.level])
                sound = sounds.effective(top.level)
                announce = {
                    "count": len(fresh),
                    "level": top.level,
                    "title": top.title,
                    "sound": None if sound["muted"] else sound,
                }
        blocking = [_occ_json(o, read_ids) for o in active.filter(level=Level.BLOCKING)]
        return Response(
            {
                "reader": False,
                "cursor": cursor,
                "announce": announce,
                "active": active.count(),
                "unread": active.exclude(id__in=read_ids).count(),
                "blocking": blocking,
            }
        )


class AlertListView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        if runtime.mode() == runtime.READER:
            return Response({"reader": True, "items": _reader_items()})
        status = request.query_params.get("status", "active")
        qs = _visible(request.user)
        if status == "active":
            qs = qs.filter(resolved_at__isnull=True)
        elif status == "resolved":
            qs = qs.filter(resolved_at__isnull=False)
        occs = list(qs[:200])
        read_ids = _reads(request.user, occs)
        items = sorted(
            (_occ_json(o, read_ids) for o in occs),
            key=lambda i: (not i["active"], -LEVEL_RANK[i["level"]], i["read"]),
        )
        return Response({"reader": False, "items": items})


class AlertReadView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def post(self, request, pk=None):
        qs = _visible(request.user)
        targets = qs.filter(pk=pk) if pk else qs.filter(resolved_at__isnull=True)
        n = 0
        for occ in targets:
            _obj, created = AlertReadState.objects.get_or_create(occurrence=occ, user=request.user)
            n += int(created)
        if pk and not targets.exists():
            raise Http404
        return Response({"marked": n})


class AlertApproveView(APIView):
    """الموافقة على تنبيه «يحتاج موافقة» (فرق وردية): للمالك أو المدير، مع ملاحظة."""

    permission_classes = [P.roles(P.SUPERVISOR)]

    def post(self, request, pk):
        occ = _visible(request.user).filter(pk=pk).first()
        if occ is None:
            raise Http404
        if occ.level != Level.APPROVAL:
            return Response(
                {"error": "invalid", "detail": "هذا التنبيه لا يحتاج موافقة"}, status=422
            )
        if occ.resolved_at is not None:
            return Response({"error": "already_resolved", "detail": "سبقت معالجته"}, status=409)
        note = str(request.data.get("note", "")).strip()
        occ.resolved_at = timezone.now()
        occ.resolution = "approved"
        occ.resolved_by = request.user
        occ.resolution_note = note[:300]
        occ.save(update_fields=["resolved_at", "resolution", "resolved_by", "resolution_note"])
        record(request.user, "alert.approve", "alert", occ.id, {"rule": occ.rule_id, "note": note})
        return Response(_occ_json(occ, set()))


class AlertRunView(APIView):
    """«افحص الآن» للمشرف (نفس الدورة الدورية)."""

    permission_classes = [P.roles(P.SUPERVISOR)]

    def post(self, request):
        return Response(engine.run_cycle())


# ---------------- الأصوات ----------------


def _asset_json(a: SoundAsset) -> dict:
    return {
        "id": str(a.id),
        "name": a.name,
        "content_type": a.content_type,
        "size_bytes": a.size_bytes,
        "url": f"/api/sounds/{a.id}/file/",
    }


class SoundsView(APIView):
    """القراءة لكل مستخدم (لتشغيل الأصوات)؛ التعديل في SoundLevelView."""

    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        return Response(
            {
                "levels": [sounds.effective(level) for level in Level.values],
                "assets": [_asset_json(a) for a in SoundAsset.objects.filter(builtin=False)],
            }
        )


class SoundLevelView(APIView):
    permission_classes = [P.perm("settings.identity")]

    def put(self, request, level):
        if level not in Level.values:
            raise Http404
        s = sounds.setting_for(level)
        changes = {}
        if "sound_id" in request.data:
            sid = request.data.get("sound_id")
            s.sound = SoundAsset.objects.get(pk=sid) if sid else None
            changes["sound_id"] = sid
        if "volume" in request.data:
            v = request.data.get("volume")
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
                return Response({"error": "invalid", "detail": "المستوى من 0 إلى 100"}, status=422)
            s.volume = v
            changes["volume"] = v
        if "muted" in request.data:
            muted = request.data.get("muted")
            if not isinstance(muted, bool):  # «false» نصاً كان يكتم (bool لنص غير فارغ)
                return Response({"error": "invalid", "detail": "الكتم قيمة منطقية"}, status=422)
            if muted and level in {Level.BLOCKING, Level.APPROVAL}:
                return Response(
                    {"error": "invalid", "detail": "لا يُكتم صوت التنبيهات الحرجة"}, status=422
                )
            s.muted = muted
            changes["muted"] = muted
        s.updated_by = request.user
        s.save()
        record(request.user, "sound.update", "sound_level", None, {"level": level, **changes})
        return Response(sounds.effective(level))


class SoundImportView(APIView):
    permission_classes = [P.perm("settings.identity")]

    def post(self, request):
        try:
            data = base64.b64decode(str(request.data.get("data_base64", "")), validate=True)
        except (binascii.Error, ValueError):
            return Response({"error": "invalid", "detail": "ملف غير صالح"}, status=422)
        try:
            asset = sounds.import_sound(str(request.data.get("name", "")), data, request.user)
        except sounds.SoundError as exc:
            return Response({"error": "invalid_sound", "detail": str(exc)}, status=422)
        record(request.user, "sound.import", "sound", asset.id, {"name": asset.name})
        return Response(_asset_json(asset), status=201)


class SoundFileView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request, pk=None, level=None):
        if level is not None:
            if level not in Level.values:
                raise Http404
            path, ctype = sounds.builtin_path(level), "audio/wav"
        else:
            asset = SoundAsset.objects.filter(pk=pk).first()
            path = sounds.asset_path(asset) if asset else None
            ctype = asset.content_type if asset else ""
        if path is None or not path.is_file():
            raise Http404
        return FileResponse(open(path, "rb"), content_type=ctype)
