"""توحيد النص للبحث والمقارنة فقط: «ارز» يجد «أرز». المخزَّن لا يتغير أبداً.

`normalize` لما كتبه المستخدم، و`normalized` للعمود نفسه داخل الاستعلام (دوال SQL قياسية، فلا
أعمدة إضافية ولا ترحيل). الاثنان من جدول واحد حتى لا يفترقا.
"""

from django.db.models import F, Value
from django.db.models.functions import Replace

# بأرقام الحروف لا بالحروف: ليست رسائل للمستخدم فلا تدخل كتالوج الترجمة
_ALEF, _WAW, _HEH, _YEH = map(chr, (0x0627, 0x0648, 0x0647, 0x064A))
_LETTERS = {
    chr(0x0623): _ALEF,  # همزة فوق الألف
    chr(0x0625): _ALEF,  # همزة تحت الألف
    chr(0x0622): _ALEF,  # المدّة
    chr(0x0671): _ALEF,  # ألف الوصل
    chr(0x0649): _YEH,  # الألف المقصورة
    chr(0x0626): _YEH,  # همزة على الياء
    chr(0x0624): _WAW,  # همزة على الواو
    chr(0x0629): _HEH,  # التاء المربوطة
}
_MARKS = {chr(c): "" for c in (0x0640, *range(0x064B, 0x0653))}  # التطويل والتشكيل
_DIGITS = {chr(0x0660 + i): str(i) for i in range(10)}
_TEXT = {**_LETTERS, **_MARKS, **_DIGITS}
_REFERENCE = {**_DIGITS, " ": "", "-": ""}


def normalize(text: str) -> str:
    return text.strip().translate(str.maketrans(_TEXT))


def normalize_reference(text: str) -> str:
    """مرجع التحويل: الأرقام العربية والمسافات والشرطات لا تفرّق بين إشعارين."""
    return "".join(text.split()).translate(str.maketrans(_REFERENCE))


def _column(name: str, table: dict[str, str]):
    expr = F(name)
    for old, new in table.items():
        expr = Replace(expr, Value(old), Value(new))
    return expr


def normalized(name: str):
    return _column(name, _TEXT)


def normalized_reference(name: str):
    return _column(name, _REFERENCE)
