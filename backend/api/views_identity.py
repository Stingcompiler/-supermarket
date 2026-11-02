"""هوية المتجر ولغته (أمر العمل 9؛ وثيقة التصميم 11). التعديل بـsettings.identity (مالك/مدير)."""

from __future__ import annotations

import base64
import binascii
import re

from django.http import FileResponse, Http404
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.core import identity, store_settings
from backend.core.branding import PRODUCT_NAME, SIGNATURE_AR, SIGNATURE_EN
from backend.core.models import Store

from . import permissions as P
from .audit import record

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
TEXT_FIELDS = {"name": 120, "name_latin": 120, "phone": 40, "address": 200, "welcome_text": 160}


def identity_json(s: Store | None) -> dict:
    prefs = store_settings.load()
    if s is None:
        return {"product_name": PRODUCT_NAME, "signature": {"ar": SIGNATURE_AR, "en": SIGNATURE_EN}}
    return {
        "name": s.name,
        "name_latin": s.name_latin,
        "phone": s.phone,
        "address": s.address,
        "welcome_text": s.welcome_text,
        "logo_url": "/api/identity/logo/" if identity.resolve(s.logo) else None,
        "image_url": "/api/identity/image/" if identity.resolve(s.identity_image) else None,
        "identity_color": s.identity_color,
        "identity_overlay": s.identity_overlay,
        "language": prefs["language"],
        "receipt_language": prefs["receipt_language"],
        "product_name": PRODUCT_NAME,
        # التوقيع ثابت خارج مساحة التخصيص ولا يُعدَّل من هنا
        "signature": {"ar": SIGNATURE_AR, "en": SIGNATURE_EN},
    }


class IdentityView(APIView):
    permission_classes = [P.perm("settings.identity", safe_allowed=P.READ_ALL)]

    def get(self, request):
        return Response(identity_json(Store.objects.first()))

    def put(self, request):
        s = Store.objects.get()
        changes: dict = {}
        for field, limit in TEXT_FIELDS.items():
            if field in request.data:
                v = str(request.data.get(field) or "").strip()
                if field == "name" and not v:
                    return Response({"error": "invalid", "detail": "اسم المتجر مطلوب"}, status=422)
                if len(v) > limit:
                    return Response(
                        {"error": "invalid", "detail": f"النص أطول من المسموح ({limit})"},
                        status=422,
                    )
                setattr(s, field, v)
                changes[field] = v
        if "identity_color" in request.data:
            v = str(request.data.get("identity_color") or "")
            if v and not HEX.match(v):
                return Response({"error": "invalid", "detail": "اللون بصيغة #RRGGBB"}, status=422)
            s.identity_color = v
            changes["identity_color"] = v
        if "identity_overlay" in request.data:
            v = request.data.get("identity_overlay")
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 80:
                return Response(
                    {"error": "invalid", "detail": "طبقة التباين من 0 إلى 80"}, status=422
                )
            s.identity_overlay = v
            changes["identity_overlay"] = v
        prefs = {}
        for key in ("language", "receipt_language"):
            if key in request.data:
                if request.data[key] not in ("ar", "en"):
                    return Response({"error": "invalid", "detail": "اللغة ar أو en"}, status=422)
                prefs[key] = request.data[key]
        s.save()
        if prefs:
            store_settings.update(**prefs)
        record(request.user, "store.identity", "store", s.id, {**changes, **prefs})
        return Response(identity_json(s))


class IdentityImageView(APIView):
    """رفع (POST base64) أو حذف (DELETE) الشعار أو خلفية الهوية؛ القراءة (GET) لأي جلسة تشغيل."""

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [P.perm("settings.identity")()]

    def _field(self, kind: str) -> str:
        if kind not in identity.KINDS:
            raise Http404
        return "logo" if kind == "logo" else "identity_image"

    def get(self, request, kind):
        s = Store.objects.first()
        p = identity.resolve(getattr(s, self._field(kind), "")) if s else None
        if p is None:
            raise Http404
        ext = p.suffix.lower().lstrip(".")
        ctype = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}.get(ext, "")
        return FileResponse(open(p, "rb"), content_type=ctype)

    def post(self, request, kind):
        field = self._field(kind)
        try:
            data = base64.b64decode(str(request.data.get("data_base64", "")), validate=True)
        except (binascii.Error, ValueError):
            return Response({"error": "invalid", "detail": "ملف غير صالح"}, status=422)
        try:
            rel = identity.save_image(kind, data)
        except identity.IdentityError as exc:
            return Response({"error": "invalid_image", "detail": str(exc)}, status=422)
        s = Store.objects.get()
        old = getattr(s, field)
        setattr(s, field, rel)
        s.save(update_fields=[field])
        identity.remove(old)
        record(request.user, "store.identity_image", "store", s.id, {"kind": kind})
        return Response(identity_json(s), status=201)

    def delete(self, request, kind):
        field = self._field(kind)
        s = Store.objects.get()
        identity.remove(getattr(s, field))
        setattr(s, field, "")
        s.save(update_fields=[field])
        record(request.user, "store.identity_image", "store", s.id, {"kind": kind, "removed": True})
        return Response(identity_json(s))


class PublicIdentityView(APIView):
    """ما تحتاجه شاشة الدخول والبدء: الاسم والشعار والترحيب واللون (بلا بيانات حساسة)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        s = Store.objects.first()
        if s is None:
            return Response({"name": ""})
        full = identity_json(s)
        keys = (
            "name",
            "name_latin",
            "welcome_text",
            "logo_url",
            "image_url",
            "identity_color",
            "identity_overlay",
            "language",
            "signature",
        )
        return Response({k: full[k] for k in keys})
