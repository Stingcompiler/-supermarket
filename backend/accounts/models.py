"""الموظفون والأدوار. المصفوفة الكاملة في المرحلة 3؛ هنا الدور ككود وفحص أدنى."""

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models

from backend.core.ids import uuid7


class RoleCode(models.TextChoices):
    OWNER = "owner", "مالك"
    MANAGER = "manager", "مدير"
    CASHIER = "cashier", "كاشير"
    STOCK = "stock", "مسؤول مخزون"
    REPORTS = "reports", "قارئ تقارير"


class Role(models.Model):
    code = models.CharField(max_length=16, primary_key=True, choices=RoleCode.choices)
    name_ar = models.CharField(max_length=60)
    name_en = models.CharField(max_length=60)
    # حد الخصم للدور بالألف من قيمة الفاتورة قبل الخصم (أمر العمل 6.3)؛ None = افتراضي الشيفرة
    discount_limit_permille = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        db_table = "accounts_role"


class UserManager(BaseUserManager):
    def create_user(self, username: str, display_name: str, role: Role, password: str, **extra):
        user = self.model(username=username, display_name=display_name, role=role, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    id = models.UUIDField(primary_key=True, default=uuid7, editable=False)
    username = models.CharField(max_length=40, unique=True)
    display_name = models.CharField(max_length=80)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="users")
    is_active = models.BooleanField(default=True)
    pin_hash = models.CharField(max_length=128, blank=True)
    pin_failed_attempts = models.PositiveSmallIntegerField(default=0)
    pin_locked_until = models.DateTimeField(null=True, blank=True)
    # عدّاد كلمة المرور مستقل عن الرقم السري: قفل أحدهما لا يقفل الآخر
    password_failed_attempts = models.PositiveSmallIntegerField(default=0)
    password_locked_until = models.DateTimeField(null=True, blank=True)
    language = models.CharField(max_length=2, default="ar")
    theme = models.CharField(max_length=6, default="system")  # system | light | dark
    created_at = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["display_name"]
    objects = UserManager()

    class Meta:
        db_table = "accounts_user"

    def __str__(self) -> str:
        return self.display_name

    @property
    def role_code(self) -> str:
        return self.role_id


class Permission(models.Model):
    """صلاحية إجراء (أمر العمل القسم 5). `delegable`: يجوز للمالك منحها لمستخدم خارج دوره."""

    code = models.CharField(max_length=40, primary_key=True)
    name_ar = models.CharField(max_length=120)
    delegable = models.BooleanField(default=True)

    class Meta:
        db_table = "accounts_permission"


class RolePermission(models.Model):
    """تعديل المالك لافتراضي الدور (الافتراضي نفسه في الشيفرة: accounts/permissions.py)."""

    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="permission_overrides")
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE, related_name="+")
    granted = models.BooleanField()
    changed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "accounts_role_permission"
        constraints = [models.UniqueConstraint(fields=["role", "permission"], name="uq_role_perm")]


class UserPermission(models.Model):
    """تفويض أو سحب لمستخدم بعينه؛ يتقدم على صلاحيات الدور."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="permission_overrides")
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE, related_name="+")
    granted = models.BooleanField()
    granted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "accounts_user_permission"
        constraints = [models.UniqueConstraint(fields=["user", "permission"], name="uq_user_perm")]
