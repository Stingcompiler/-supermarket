"""مصفوفة الصلاحيات (أمر العمل القسم 5) وفحصها.

المالك يملك كل شيء دائماً. غيره: تفويض المستخدم (منح/سحب) يتقدم، ثم صلاحيات دوره.
«بتفويض» في المصفوفة = ليست افتراضية للدور، ويجوز للمالك منحها لمستخدم.
"""

from .models import Permission, Role, RoleCode, RolePermission, User, UserPermission

OWN, MGR, CSH, STK, RPT = (
    RoleCode.OWNER,
    RoleCode.MANAGER,
    RoleCode.CASHIER,
    RoleCode.STOCK,
    RoleCode.REPORTS,
)

# الرمز: (الاسم، الأدوار الافتراضية، قابلة للتفويض)
CATALOG: dict[str, tuple[str, set, bool]] = {
    "sale.post": ("بيع وتحصيل", {OWN, MGR, CSH}, True),
    "shift.own": ("فتح وإغلاق ورديته", {OWN, MGR, CSH}, True),
    "sale.discount_over_limit": ("خصم فوق الحد", {OWN, MGR}, True),
    "sale.return": ("مرتجع وعكس فاتورة", {OWN, MGR}, True),
    "sale.over_credit_limit": ("اعتماد تجاوز سقف الدين", {OWN, MGR}, True),
    "sale.negative_stock": ("اعتماد بيع برصيد سالب", {OWN, MGR}, True),
    "receipt.manual_allocation": ("تخصيص يدوي للسندات", {OWN, MGR}, True),
    "cash.out": ("مصروفات وسحب من الدرج", {OWN, MGR}, True),
    "credit.apply": ("تطبيق رصيد العميل المقدم على ديونه", {OWN, MGR, CSH}, True),
    "debt.waive": ("إعفاء من دين", {OWN}, False),
    "opening_balance.post": ("أرصدة افتتاحية", {OWN}, False),
    "customer.create": ("إنشاء عميل", {OWN, MGR, CSH}, True),
    "customer.credit": ("تفعيل الآجل ورفع السقف", {OWN}, True),
    "bank.confirm": ("تأكيد تحويلات بنكك", {OWN, MGR}, True),
    "cost.view": ("عرض التكلفة والأرباح", {OWN}, True),
    "purchase.manage": ("المشتريات والموردون والتكلفة", {OWN}, True),
    "catalog.manage": ("الأصناف والأسعار الفردية", {OWN, MGR, STK}, True),
    "catalog.reprice": ("إعادة التسعير الجمعي", {OWN}, True),
    "inventory.count": ("الجرد والتسويات", {OWN, MGR, STK}, True),
    "backup.create": ("إنشاء نسخة احتياطية", {OWN, MGR}, True),
    "backup.restore": ("استعادة قاعدة التشغيل", {OWN}, False),
    "settings.identity": ("الأصوات وهوية المتجر", {OWN, MGR}, False),
    "staff.manage": ("الموظفون والصلاحيات", {OWN}, False),
    "audit.view": ("سجل العمليات", {OWN, MGR}, True),
    "reports.view": ("التقارير", {OWN, MGR, RPT}, True),
}


# حد الخصم الافتراضي لكل دور بالألف من قيمة الفاتورة قبل الخصم (أمر العمل 6.3).
# المالك بلا حد؛ فوق الحد يحتاج اعتماد من يملك sale.discount_over_limit ويُسجَّل من أجاز.
DISCOUNT_LIMIT_PERMILLE: dict[str, int] = {OWN: 1000, MGR: 150, CSH: 50, STK: 0, RPT: 0}
MAX_PERMILLE = 1000


def discount_limit_permille(role_code: str) -> int:
    """حد الدور: ما ضبطه المالك على الدور إن وُجد، وإلا الافتراضي. المالك دائماً 1000."""
    if role_code == RoleCode.OWNER:
        return MAX_PERMILLE
    role = Role.objects.filter(pk=role_code).only("discount_limit_permille").first()
    if role is not None and role.discount_limit_permille is not None:
        return min(role.discount_limit_permille, MAX_PERMILLE)
    return DISCOUNT_LIMIT_PERMILLE.get(role_code, 0)


def seed(apps=None) -> None:
    """ينشئ صفوف الصلاحيات إن غابت (آمن للتكرار). افتراضيات الأدوار في CATALOG لا في القاعدة."""
    perm_model = apps.get_model("accounts", "Permission") if apps else Permission
    for code, (name, _roles, delegable) in CATALOG.items():
        perm_model.objects.update_or_create(
            code=code, defaults={"name_ar": name, "delegable": delegable}
        )


def role_default(role_code: str, code: str) -> bool:
    return role_code in CATALOG[code][1]


def _delegable(code: str) -> bool:
    return CATALOG[code][2]


def role_has(role_code: str, code: str) -> bool:
    if role_code == RoleCode.OWNER:
        return True
    override = RolePermission.objects.filter(role_id=role_code, permission_id=code).first()
    if override is None:
        return role_default(role_code, code)
    if override.granted and not _delegable(code):
        # غير القابلة للتفويض لا تُمنح بصف: صف قديم أو من قاعدة مستعادة يُهمل (دفاع في العمق،
        # 4-S3)؛ السحب نافذ دائماً
        return role_default(role_code, code)
    return override.granted


def has_perm(user: User | None, code: str) -> bool:
    if user is None or not getattr(user, "is_active", False):
        return False
    if code not in CATALOG:
        raise KeyError(f"صلاحية غير معروفة: {code}")
    if user.role_id == RoleCode.OWNER:
        return True
    override = UserPermission.objects.filter(user=user, permission_id=code).first()
    if override is not None and (not override.granted or _delegable(code)):
        return override.granted
    return role_has(user.role_id, code)


def effective_perms(user: User) -> list[str]:
    return sorted(code for code in CATALOG if has_perm(user, code))
