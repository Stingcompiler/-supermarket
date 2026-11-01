"""الإعداد الأول، الدخول والخروج، وحالة التطبيق."""

import hashlib
import secrets
import threading

from django.db import transaction
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.models import Role, RoleCode, User
from backend.backup import crypto, phrase
from backend.core import runtime, store_settings
from backend.core.models import Store
from backend.core.version import app_version

from .auth import LoginError, check_credentials, end_session, set_pin, start_session

ROLE_LABELS_EN = {
    "owner": "Owner",
    "manager": "Manager",
    "cashier": "Cashier",
    "stock": "Stock keeper",
    "reports": "Report reader",
}

# الإعداد المعلّق في الذاكرة فقط بين الخطوتين؛ العبارة لا تُكتب على القرص أبداً.
_pending_lock = threading.Lock()
_pending: dict | None = None


def user_json(u: User) -> dict:
    return {
        "id": str(u.id),
        "username": u.username,
        "display_name": u.display_name,
        "role": u.role_id,
        "role_label": u.role.name_ar,
        "language": u.language,
        "has_pin": bool(u.pin_hash),
    }


def key_fingerprint(key: bytes) -> str:
    return hashlib.sha256(b"raf-key-check|" + key).hexdigest()[:32]


class StatusView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        store = Store.objects.first()
        return Response(
            {
                "mode": runtime.mode(),
                "reader": runtime.reader_info(),
                "setup_completed": bool(store and store.setup_completed),
                "store_name": store.name if store else "",
                "app_version": app_version(),
                "accepting_writes": runtime.accepting_writes(),
            }
        )


class SetupStartSerializer(serializers.Serializer):
    store_name = serializers.CharField(max_length=120)
    store_phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    owner_username = serializers.RegexField(r"^[A-Za-z0-9_.-]{3,40}$")
    owner_display_name = serializers.CharField(max_length=80)
    owner_password = serializers.CharField(min_length=8, max_length=128)


class SetupStartView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        global _pending
        if Store.objects.exists():
            return Response({"error": "already_setup", "detail": "المتجر مُعدّ بالفعل"}, status=409)
        ser = SetupStartSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        words = phrase.generate()
        positions = sorted(secrets.SystemRandom().sample(range(12), 3))
        token = secrets.token_urlsafe(16)
        with _pending_lock:
            _pending = {
                "token": token,
                "data": ser.validated_data,
                "phrase": words,
                "positions": positions,
            }
        return Response(
            {
                "token": token,
                "phrase": words.split(),
                "confirm_positions": [p + 1 for p in positions],
            }
        )


class SetupFinishView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        global _pending
        with _pending_lock:
            pending = _pending
        if pending is None or request.data.get("token") != pending["token"]:
            return Response({"error": "no_pending", "detail": "ابدأ الإعداد من جديد"}, status=409)
        if Store.objects.exists():
            return Response({"error": "already_setup", "detail": "المتجر مُعدّ بالفعل"}, status=409)
        given = request.data.get("words") or {}
        expected = pending["phrase"].split()
        for pos in pending["positions"]:
            if phrase.normalize(str(given.get(str(pos + 1), ""))) != expected[pos]:
                return Response(
                    {
                        "error": "phrase_mismatch",
                        "detail": f"الكلمة رقم {pos + 1} غير مطابقة. راجع ما كتبته.",
                    },
                    status=422,
                )
        d = pending["data"]
        salt = crypto.new_salt()
        key = crypto.derive_key(pending["phrase"], salt)
        with transaction.atomic():
            store = Store.objects.create(
                name=d["store_name"],
                phone=d.get("store_phone", ""),
                kdf_salt=salt,
                setup_completed=True,
            )
            for code, label in RoleCode.choices:
                Role.objects.get_or_create(
                    code=code, defaults={"name_ar": label, "name_en": ROLE_LABELS_EN[code]}
                )
            owner = User.objects.create_user(
                d["owner_username"],
                d["owner_display_name"],
                Role.objects.get(code="owner"),
                d["owner_password"],
            )
        crypto.store_device_key(store.id, key)
        store_settings.update(backup_key_fingerprint=key_fingerprint(key))
        with _pending_lock:
            _pending = None
        start_session(request, owner)
        return Response({"user": user_json(owner), "store_name": store.name}, status=201)


class UsersForLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(
            [
                {
                    "username": u.username,
                    "display_name": u.display_name,
                    "role": u.role_id,
                    "role_label": u.role.name_ar,
                    "uses_password": u.role_id == RoleCode.OWNER or not u.pin_hash,
                }
                for u in User.objects.select_related("role")
                .filter(is_active=True)
                .order_by("display_name")
            ]
        )


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        username = str(request.data.get("username", ""))
        try:
            user = (
                check_credentials(
                    username, password=request.data.get("password"), pin=request.data.get("pin")
                )
                if "password" in request.data
                else check_credentials(username, pin=request.data.get("pin"))
            )
        except LoginError as exc:
            body = {"error": "login_failed", "detail": exc.message}
            if exc.locked_until:
                body["locked_until"] = exc.locked_until.isoformat()
            if exc.remaining is not None:
                body["remaining_attempts"] = exc.remaining
            return Response(body, status=401 if not exc.locked_until else 423)
        if runtime.mode() == runtime.READER and user.role_id not in (
            RoleCode.OWNER,
            RoleCode.MANAGER,
        ):
            return Response(
                {"error": "login_failed", "detail": "وضع التقارير للمالك والمدير فقط"}, status=403
            )
        start_session(request, user)
        return Response({"user": user_json(user)})


class LogoutView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        end_session(request)
        return Response({"ok": True})


class MeView(APIView):
    def get(self, request):
        return Response({"user": user_json(request.user)})


class StaffSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[A-Za-z0-9_.-]{3,40}$")
    display_name = serializers.CharField(max_length=80)
    role = serializers.ChoiceField(
        choices=[RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.STOCK, RoleCode.REPORTS]
    )
    password = serializers.CharField(min_length=8, max_length=128)
    pin = serializers.RegexField(r"^\d{4,6}$", required=False)


class StaffView(APIView):
    """إضافة موظف (المالك فقط في 2ب؛ المصفوفة الكاملة في المرحلة 3)."""

    def get(self, request):
        return Response(
            [user_json(u) for u in User.objects.select_related("role").order_by("display_name")]
        )

    def post(self, request):
        if request.user.role_id != RoleCode.OWNER:
            return Response(
                {"error": "permission_denied", "detail": "المالك فقط يضيف موظفين"}, status=403
            )
        ser = StaffSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if User.objects.filter(username=d["username"]).exists():
            return Response({"error": "exists", "detail": "اسم المستخدم مستخدم"}, status=409)
        user = User.objects.create_user(
            d["username"], d["display_name"], Role.objects.get(code=d["role"]), d["password"]
        )
        if d.get("pin"):
            set_pin(user, d["pin"])
            user.save()
        return Response(user_json(user), status=201)


class MyPinView(APIView):
    def post(self, request):
        user = request.user
        if user.role_id == RoleCode.OWNER:
            return Response({"error": "invalid", "detail": "المالك يدخل بكلمة المرور"}, status=422)
        if not user.check_password(str(request.data.get("password", ""))):
            return Response(
                {"error": "login_failed", "detail": "كلمة المرور غير صحيحة"}, status=401
            )
        try:
            set_pin(user, str(request.data.get("pin", "")))
        except ValueError as exc:
            return Response({"error": "invalid", "detail": str(exc)}, status=422)
        user.save()
        return Response({"ok": True})
