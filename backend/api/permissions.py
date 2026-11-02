from rest_framework.permissions import BasePermission

from backend.accounts.models import RoleCode

SALE = {RoleCode.OWNER, RoleCode.MANAGER, RoleCode.CASHIER}
SUPERVISOR = {RoleCode.OWNER, RoleCode.MANAGER}
STOCK = {RoleCode.OWNER, RoleCode.MANAGER, RoleCode.STOCK}
READ_ALL = {RoleCode.OWNER, RoleCode.MANAGER, RoleCode.CASHIER, RoleCode.STOCK, RoleCode.REPORTS}
OWNER = {RoleCode.OWNER}


def roles(allowed: set, safe_allowed: set | None = None):
    """صلاحية بالدور؛ `safe_allowed` لقراءة أوسع (GET) إن لزم."""

    class _Perm(BasePermission):
        message = "لا تملك صلاحية هذا الإجراء"

        def has_permission(self, request, view):
            user = request.user
            if not getattr(user, "is_authenticated", False):
                return False
            if safe_allowed is not None and request.method in ("GET", "HEAD", "OPTIONS"):
                return user.role_id in safe_allowed
            return user.role_id in allowed

    _Perm.__name__ = f"Roles_{'_'.join(sorted(allowed))}"
    return _Perm


def perm(code: str, safe_allowed: set | None = None):
    """صلاحية بالمصفوفة (تفويض المستخدم ثم تعديل الدور ثم الافتراضي). GET بالدور إن حُدد."""
    from backend.accounts.permissions import has_perm

    class _Perm(BasePermission):
        message = "لا تملك صلاحية هذا الإجراء"

        def has_permission(self, request, view):
            user = request.user
            if not getattr(user, "is_authenticated", False):
                return False
            if safe_allowed is not None and request.method in ("GET", "HEAD", "OPTIONS"):
                return user.role_id in safe_allowed
            return has_perm(user, code)

    _Perm.__name__ = f"Perm_{code.replace('.', '_')}"
    return _Perm
