"""جلسة الموظف فوق جلسة التشغيل.

لا يُستخدم `django.contrib.auth.login` (يكتب last_login عبر إشارة)؛ المعرّف يُحفظ في
الكوكي الموقّعة. لا كتابة إلا عدّادا المحاولات الخاطئة في وضع المتجر.
"""

import datetime as dt

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from backend.accounts.models import RoleCode, User
from backend.core import runtime

SESSION_USER = "raf_user"
PIN_MAX_ATTEMPTS = 5
PIN_LOCK_MINUTES = 15
# أرخى من الرقم السري عمداً: كلمة المرور أطول، وقفل المالك طويلاً يعطّل المتجر
PASSWORD_MAX_ATTEMPTS = 10
PASSWORD_LOCK_MINUTES = 5


class StaffSessionAuthentication(BaseAuthentication):
    def authenticate(self, request):
        raw = request._request.session.get(SESSION_USER)
        if not raw:
            return None
        user = User.objects.select_related("role").filter(pk=raw, is_active=True).first()
        if user is None:
            request._request.session.pop(SESSION_USER, None)
            raise AuthenticationFailed("انتهت الجلسة")
        return user, None

    def authenticate_header(self, request):
        return "Session"


class LoginError(Exception):
    def __init__(self, message, *, locked_until=None, remaining=None):
        super().__init__(message)
        self.message = message
        self.locked_until = locked_until
        self.remaining = remaining


def set_pin(user: User, pin: str) -> None:
    if not (pin.isdigit() and 4 <= len(pin) <= 6):
        raise ValueError("الرقم السري من 4 إلى 6 أرقام")
    user.pin_hash = make_password(pin)
    user.pin_failed_attempts = 0
    user.pin_locked_until = None


def check_credentials(
    username: str, *, password: str | None = None, pin: str | None = None
) -> User:
    user = User.objects.select_related("role").filter(username=username, is_active=True).first()
    if user is None:
        raise LoginError("اسم المستخدم أو الرقم السري غير صحيح")
    if password is not None:
        if runtime.mode() == runtime.READER:
            # قاعدة للقراءة فقط: لا setter لترقية التجزئة، ولا عدّاد محاولات
            if not check_password(password, user.password):
                raise LoginError("اسم المستخدم أو كلمة المرور غير صحيحة")
            return user
        return _check_store_password(user, password)
    if pin is None:
        raise LoginError("أدخل الرقم السري")
    if runtime.mode() == runtime.READER:
        raise LoginError("وضع التقارير: الدخول بكلمة مرور المالك فقط")
    if user.role_id == RoleCode.OWNER:
        raise LoginError("حساب المالك يدخل بكلمة المرور لا بالرقم السري")
    now = timezone.now()
    if user.pin_locked_until and user.pin_locked_until > now:
        raise LoginError("الحساب مقفل مؤقتاً بعد محاولات خاطئة", locked_until=user.pin_locked_until)
    if user.pin_hash and check_password(pin, user.pin_hash):
        if user.pin_failed_attempts or user.pin_locked_until:
            user.pin_failed_attempts = 0
            user.pin_locked_until = None
            user.save(update_fields=["pin_failed_attempts", "pin_locked_until"])
        return user
    user.pin_failed_attempts += 1
    remaining = PIN_MAX_ATTEMPTS - user.pin_failed_attempts
    if remaining <= 0:
        user.pin_locked_until = now + dt.timedelta(minutes=PIN_LOCK_MINUTES)
        user.pin_failed_attempts = 0
        user.save(update_fields=["pin_failed_attempts", "pin_locked_until"])
        raise LoginError(
            "قُفل الحساب 15 دقيقة بعد 5 محاولات خاطئة", locked_until=user.pin_locked_until
        )
    user.save(update_fields=["pin_failed_attempts"])
    raise LoginError("الرقم السري غير صحيح", remaining=remaining)


def _check_store_password(user: User, password: str) -> User:
    now = timezone.now()
    if user.password_locked_until and user.password_locked_until > now:
        raise LoginError(
            "الحساب مقفل مؤقتاً بعد محاولات خاطئة", locked_until=user.password_locked_until
        )
    fields = ["password_failed_attempts", "password_locked_until"]
    if user.check_password(password):
        if user.password_failed_attempts or user.password_locked_until:
            clear_password_lock(user)
            user.save(update_fields=fields)
        return user
    user.password_failed_attempts += 1
    if user.password_failed_attempts >= PASSWORD_MAX_ATTEMPTS:
        user.password_locked_until = now + dt.timedelta(minutes=PASSWORD_LOCK_MINUTES)
        user.password_failed_attempts = 0
        user.save(update_fields=fields)
        raise LoginError(
            "قُفل الدخول بكلمة المرور 5 دقائق بعد 10 محاولات خاطئة",
            locked_until=user.password_locked_until,
        )
    user.save(update_fields=fields)
    raise LoginError("اسم المستخدم أو كلمة المرور غير صحيحة")


def clear_password_lock(user: User) -> None:
    user.password_failed_attempts = 0
    user.password_locked_until = None


def verify_supervisor(username: str, pin: str) -> User:
    """اعتماد مشرف داخل طلب آخر: مدير بالرقم السري، أو مالك بكلمة المرور في حقل pin."""
    user = User.objects.select_related("role").filter(username=username, is_active=True).first()
    if user is None or user.role_id not in (RoleCode.OWNER, RoleCode.MANAGER):
        raise LoginError("ليس مشرفاً")
    if user.role_id == RoleCode.OWNER:
        return check_credentials(username, password=pin)
    return check_credentials(username, pin=pin)


def start_session(request, user: User) -> None:
    session = request._request.session if hasattr(request, "_request") else request.session
    session[SESSION_USER] = str(user.id)


def end_session(request) -> None:
    session = request._request.session if hasattr(request, "_request") else request.session
    session.pop(SESSION_USER, None)
