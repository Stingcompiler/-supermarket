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

from . import permissions as P
from .audit import record
from .auth import (
    LoginError,
    check_credentials,
    clear_password_lock,
    end_session,
    set_pin,
    start_session,
)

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
    from backend.accounts.permissions import discount_limit_permille, effective_perms

    return {
        "perms": effective_perms(u),
        "is_active": u.is_active,
        "id": str(u.id),
        "username": u.username,
        "display_name": u.display_name,
        "role": u.role_id,
        "role_label": u.role.name_ar,
        "language": u.language,
        "theme": u.theme,
        "discount_limit_permille": discount_limit_permille(u.role_id),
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
                "allow_negative_stock": bool(store and store.allow_negative_stock),
                "language": store_settings.load()["language"],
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


class RoleDiscountLimitsView(APIView):
    """حدود الخصم لكل دور (أمر العمل 6.3): القراءة للمشرف، التعديل للمالك فقط."""

    permission_classes = [P.roles(P.OWNER, safe_allowed=P.SUPERVISOR)]

    def get(self, request):
        from backend.accounts.permissions import DISCOUNT_LIMIT_PERMILLE, discount_limit_permille

        return Response(
            {
                "roles": [
                    {
                        "code": r.code,
                        "name_ar": r.name_ar,
                        "limit_permille": discount_limit_permille(r.code),
                        "default_permille": DISCOUNT_LIMIT_PERMILLE.get(r.code, 0),
                        "editable": r.code != RoleCode.OWNER,
                    }
                    for r in Role.objects.order_by("code")
                ]
            }
        )

    def put(self, request):
        from backend.accounts.permissions import MAX_PERMILLE

        code = request.data.get("role")
        value = request.data.get("limit_permille")
        role = Role.objects.filter(pk=code).first()
        if role is None or role.code == RoleCode.OWNER:
            return Response(
                {"error": "invalid", "detail": "دور غير معروف أو غير قابل للتعديل"}, status=422
            )
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_PERMILLE
        ):
            return Response(
                {"error": "invalid", "detail": "حد الخصم بالألف من 0 إلى 1000 أو فارغ للافتراضي"},
                status=422,
            )
        role.discount_limit_permille = value
        role.save(update_fields=["discount_limit_permille"])
        record(request.user, "role.discount_limit", "role", None, {"role": code, "limit": value})
        return self.get(request)


LANGUAGES = ("ar", "en")
THEMES = ("system", "light", "dark")


class MeView(APIView):
    def get(self, request):
        return Response({"user": user_json(request.user)})

    def patch(self, request):
        """تفضيلات الموظف نفسه: اللغة والمظهر (أمر العمل 9: لغة الموظف تُحفظ له)."""
        u = request.user
        fields = []
        if "language" in request.data:
            if request.data["language"] not in LANGUAGES:
                return Response({"error": "invalid", "detail": "اللغة ar أو en"}, status=422)
            u.language = request.data["language"]
            fields.append("language")
        if "theme" in request.data:
            if request.data["theme"] not in THEMES:
                return Response(
                    {"error": "invalid", "detail": "المظهر system أو light أو dark"}, status=422
                )
            u.theme = request.data["theme"]
            fields.append("theme")
        if fields:
            u.save(update_fields=fields)
        return Response({"user": user_json(u)})


class StaffSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[A-Za-z0-9_.-]{3,40}$")
    display_name = serializers.CharField(max_length=80)
    role = serializers.ChoiceField(
        choices=[RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.STOCK, RoleCode.REPORTS]
    )
    password = serializers.CharField(min_length=8, max_length=128)
    pin = serializers.RegexField(r"^\d{4,6}$", required=False)


def _owner_only(request):
    from backend.accounts.permissions import has_perm

    if not has_perm(request.user, "staff.manage"):
        return Response(
            {"error": "permission_denied", "detail": "المالك فقط يدير الموظفين"}, status=403
        )
    return None


class StaffView(APIView):
    """الموظفون: قائمة للجميع المصادَقين، والإضافة للمالك."""

    def get(self, request):
        return Response(
            [
                user_json(u)
                for u in User.objects.select_related("role").order_by("-is_active", "display_name")
            ]
        )

    def post(self, request):
        if (denied := _owner_only(request)) is not None:
            return denied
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
        record(
            request.user,
            "staff.create",
            "user",
            user.id,
            {"username": user.username, "role": user.role_id},
        )
        return Response(user_json(user), status=201)


class StaffDetailView(APIView):
    """تعديل موظف: تعطيل/تفعيل (لا حذف)، الاسم، الدور، إعادة تعيين كلمة المرور أو PIN."""

    def patch(self, request, pk):
        if (denied := _owner_only(request)) is not None:
            return denied
        user = User.objects.select_related("role").get(pk=pk)
        if user.role_id == RoleCode.OWNER:
            return Response(
                {"error": "invalid", "detail": "حساب المالك لا يُعدَّل من هنا"}, status=422
            )
        changes = {}
        if "is_active" in request.data:
            user.is_active = bool(request.data["is_active"])
            changes["is_active"] = user.is_active
        if "display_name" in request.data:
            user.display_name = str(request.data["display_name"])[:80]
            changes["display_name"] = user.display_name
        if "role" in request.data:
            role = str(request.data["role"])
            if role not in (RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.STOCK, RoleCode.REPORTS):
                return Response({"error": "invalid", "detail": "دور غير صالح"}, status=422)
            user.role = Role.objects.get(code=role)
            changes["role"] = role
        if request.data.get("password"):
            if len(str(request.data["password"])) < 8:
                return Response(
                    {"error": "invalid", "detail": "كلمة المرور 8 أحرف على الأقل"}, status=422
                )
            user.set_password(str(request.data["password"]))
            clear_password_lock(user)
            changes["password"] = "reset"
        if request.data.get("pin"):
            try:
                set_pin(user, str(request.data["pin"]))
            except ValueError as exc:
                return Response({"error": "invalid", "detail": str(exc)}, status=422)
            changes["pin"] = "reset"
        user.save()
        record(request.user, "staff.update", "user", user.id, changes)
        return Response(user_json(user))


class PermissionMatrixView(APIView):
    """مصفوفة الأدوار × الصلاحيات وتفويضات المستخدمين. القراءة لكل مصادَق؛ التعديل للمالك."""

    def get(self, request):
        from backend.accounts.models import RolePermission, UserPermission
        from backend.accounts.permissions import CATALOG, role_default, role_has

        roles = [r for r in Role.objects.order_by("code")]
        return Response(
            {
                "permissions": [
                    {"code": c, "name_ar": n, "delegable": dlg}
                    for c, (n, _r, dlg) in CATALOG.items()
                ],
                "roles": [
                    {
                        "code": r.code,
                        "name_ar": r.name_ar,
                        "grants": {c: role_has(r.code, c) for c in CATALOG},
                        "defaults": {
                            c: r.code == RoleCode.OWNER or role_default(r.code, c) for c in CATALOG
                        },
                    }
                    for r in roles
                ],
                "role_overrides": [
                    {"role": o.role_id, "permission": o.permission_id, "granted": o.granted}
                    for o in RolePermission.objects.all()
                ],
                "user_overrides": [
                    {
                        "user_id": str(o.user_id),
                        "user": o.user.display_name,
                        "permission": o.permission_id,
                        "granted": o.granted,
                        "granted_by": o.granted_by.display_name,
                        "at": o.created_at.isoformat(),
                    }
                    for o in UserPermission.objects.select_related("user", "granted_by")
                ],
            }
        )

    def put(self, request):
        """{role|user_id, permission, granted}؛ granted=null يعيد الافتراضي."""
        from backend.accounts.models import RolePermission, UserPermission
        from backend.accounts.permissions import CATALOG

        if (denied := _owner_only(request)) is not None:
            return denied
        code = str(request.data.get("permission", ""))
        if code not in CATALOG:
            return Response({"error": "invalid", "detail": "صلاحية غير معروفة"}, status=422)
        granted = request.data.get("granted")
        if granted is not None and not isinstance(granted, bool):
            return Response(
                {"error": "invalid", "detail": "granted قيمة منطقية أو null"}, status=422
            )
        if "role" in request.data:
            role = str(request.data["role"])
            if role == RoleCode.OWNER:
                return Response(
                    {"error": "invalid", "detail": "المالك يملك كل الصلاحيات"}, status=422
                )
            if role not in RoleCode.values:  # وإلا IntegrityError (500) عند الكتابة (4-S4)
                return Response({"error": "invalid", "detail": "دور غير معروف"}, status=422)
            if granted is True and not CATALOG[code][2]:
                # غير القابلة للتفويض (إعفاء، أرصدة افتتاحية، استعادة، موظفون) لا تُمنح لدور أيضاً
                return Response({"error": "invalid", "detail": "هذه الصلاحية لا تُفوَّض"}, status=422)
            if granted is None:
                RolePermission.objects.filter(role_id=role, permission_id=code).delete()
            else:
                RolePermission.objects.update_or_create(
                    role_id=role,
                    permission_id=code,
                    defaults={"granted": granted, "changed_by": request.user},
                )
            record(
                request.user,
                "permission.role",
                "role",
                None,
                {"role": role, "permission": code, "granted": granted},
            )
        elif "user_id" in request.data:
            user = User.objects.get(pk=request.data["user_id"])
            if user.role_id == RoleCode.OWNER:
                return Response(
                    {"error": "invalid", "detail": "المالك يملك كل الصلاحيات"}, status=422
                )
            if granted is True and not CATALOG[code][2]:
                return Response({"error": "invalid", "detail": "هذه الصلاحية لا تُفوَّض"}, status=422)
            if granted is None:
                UserPermission.objects.filter(user=user, permission_id=code).delete()
            else:
                UserPermission.objects.update_or_create(
                    user=user,
                    permission_id=code,
                    defaults={"granted": granted, "granted_by": request.user},
                )
            record(
                request.user,
                "permission.user",
                "user",
                user.id,
                {"permission": code, "granted": granted},
            )
        else:
            return Response({"error": "invalid", "detail": "حدد role أو user_id"}, status=422)
        return self.get(request)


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
