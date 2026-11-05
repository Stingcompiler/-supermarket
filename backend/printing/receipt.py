"""مُرسِّم الإيصال: بيانات → صورة أحادية بعرض الطابعة → ESC/POS raster (GS v 0).

لا نص عربي خام للطابعة ولا code pages: العربية تُشكَّل بـarabic-reshaper وتُرتَّب
بـpython-bidi وتُرسم بخط Noto Naskh Arabic المضمّن، ثم تُرسل كصورة.
الأرقام غربية دائماً. المبالغ أعداد صحيحة بالجنيه، الكميات بوحدة الألف.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache

from arabic_reshaper import ArabicReshaper
from bidi.algorithm import get_display
from escpos.printer import Dummy
from PIL import Image, ImageDraw, ImageFont

from backend.core import i18n
from backend.core.branding import PRODUCT_NAME, SIGNATURE_AR, SIGNATURE_EN
from backend.platform.paths import resource_dir

PAPER_WIDTHS = {58: 384, 80: 576}
INITIAL_HEIGHT = 2000
FONT_DIR = ("backend", "printing", "fonts")
ESC_INIT = b"\x1b@"
GS_RASTER = b"\x1dv0"
TEST_BANNER = "نسخة تجريبية — ليست فاتورة"
CURRENCY = "ج.س"
CURRENCY_EN = "SDG"


@dataclass(frozen=True)
class ReceiptLine:
    name: str
    qty_milli: int
    unit_price: int
    total: int
    # سطر التفصيل تحت الاسم؛ None = «الكمية × سعر الوحدة». للمرتجع: الكمية ووحدتها فقط، لأن
    # المبلغ بعد خصم الفاتورة لا يساوي الكمية × السعر
    detail: str | None = None


@dataclass(frozen=True)
class ReceiptData:
    store_name: str
    issued_at: datetime
    lines: list[ReceiptLine]
    total: int | None  # None: مستند بلا إجمالي فاتورة (ملخص الوردية)
    reference: str = ""
    is_test: bool = False
    footer_lines: list[str] = field(default_factory=list)
    banner: str = ""  # مثلاً «نسخة» عند إعادة الطباعة
    title: str = ""  # «إيصال سداد» أو «مرتجع مبيعات»؛ الفاتورة بلا عنوان
    totals: list[tuple[str, str]] = field(default_factory=list)  # (تسمية، قيمة) بعد الإجمالي
    lang: str = "ar"  # لغة الإيصال: إعداد متجر مستقل؛ التسميات تُترجم بكتالوج الخادم


def sample_test_receipt(now: datetime) -> ReceiptData:
    """فاتورة تجريبية للإعداد: ثلاثة بنود ثابتة، وتُعلَّم «نسخة تجريبية» صراحة."""
    lines = [
        ReceiptLine("سكر كنانة 1 كجم", 2_000, 1_500, 3_000),
        ReceiptLine("زيت فول صافي", 1_000, 4_250, 4_250),
        ReceiptLine("عدس أحمر (موزون)", 750, 2_400, 1_800),
    ]
    return ReceiptData(
        store_name=PRODUCT_NAME,
        issued_at=now,
        lines=lines,
        total=sum(line.total for line in lines),
        reference="TEST-0001",
        is_test=True,
    )


# ---------- أدوات النص ----------


# الحركات (الشدة مثلاً) تُبقى ثم تُوضع يدوياً فوق حرفها (محرك Pillow الأساسي لا يضعها).
_reshaper = ArabicReshaper(configuration={"delete_harakat": False})
_EASTERN_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def visual(text: str) -> str:
    """تشكيل وترتيب العربية للعرض المرئي، بأرقام غربية دائماً.

    bidi.algorithm (لا bidi.get_display الجديد) لأنه يعكس الأقواس في المقاطع RTL.
    """
    return get_display(_reshaper.reshape(text.translate(_EASTERN_DIGITS)))


def _clusters(vis: str) -> list[tuple[str, str]]:
    """(حرف أساسي، حركاته). في الترتيب المرئي تسبق الحركات حرفها."""
    out, marks = [], ""
    for ch in vis:
        if unicodedata.combining(ch):
            marks += ch
        else:
            out.append((ch, marks))
            marks = ""
    if marks:
        out.append(("", marks))
    return out


def money(amount: int) -> str:
    if not isinstance(amount, int):
        raise TypeError("المبالغ أعداد صحيحة بالجنيه")
    return f"{amount:,}"


def qty(qty_milli: int) -> str:
    whole, frac = divmod(qty_milli, 1000)
    if frac == 0:
        return str(whole)
    return f"{whole}.{frac:03d}".rstrip("0")


@cache
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "NotoNaskhArabic-Bold.ttf" if bold else "NotoNaskhArabic-Regular.ttf"
    path = resource_dir().joinpath(*FONT_DIR, name)
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)


# ---------- الرسم ----------


class _Canvas:
    def __init__(self, width: int):
        self.width = width
        self.scale = width / 384
        self.margin = round(8 * self.scale)
        self.img = Image.new("L", (width, INITIAL_HEIGHT), 255)
        self.draw = ImageDraw.Draw(self.img)
        self.y = round(6 * self.scale)

    def _reserve(self, height: int) -> None:
        """يوسّع اللوحة عند الحاجة؛ الإيصال الطويل لا يُقص."""
        needed = self.y + height + self.px(20)
        if needed <= self.img.height:
            return
        grown = Image.new("L", (self.width, max(needed, self.img.height * 2)), 255)
        grown.paste(self.img, (0, 0))
        self.img, self.draw = grown, ImageDraw.Draw(grown)

    def px(self, n: float) -> int:
        return round(n * self.scale)

    def font(self, size: int, bold: bool = False):
        return _font(self.px(size), bold)

    def _w(self, vis, font):
        return round(font.getlength("".join(b for b, _ in _clusters(vis))))

    def _text(self, xy, vis, font, fill):
        """يرسم نصاً مرئياً ويضع كل حركة في منتصف حرفها."""
        x, y = xy
        clusters = _clusters(vis)
        bases = "".join(b for b, _ in clusters)
        self.draw.text((x, y), bases, font=font, fill=fill)
        offset = 0.0
        for base, marks in clusters:
            width = font.getlength(base)
            if marks:
                bl, _, br, _ = font.getbbox(base) if base else (0, 0, 0, 0)
                centre = x + offset + (bl + br) / 2
                for mark in marks:
                    ml, _, mr, _ = font.getbbox(mark)
                    self.draw.text((round(centre - (ml + mr) / 2), y), mark, font=font, fill=fill)
            offset += width

    def _h(self, font):
        ascent, descent = font.getmetrics()
        return ascent + descent

    def row(self, right: str = "", left: str = "", size=22, bold=False):
        """سطر بنص عربي على اليمين (بداية RTL) ونص على اليسار (مبالغ عادة)."""
        font = self.font(size, bold)
        self._reserve(self._h(font))
        if right:
            vis = visual(right)
            self._text((self.width - self.margin - self._w(vis, font), self.y), vis, font, 0)
        if left:
            self._text((self.margin, self.y), visual(left), font, 0)
        self.y += self._h(font)

    def center(self, text: str, size=22, bold=False, invert=False):
        font = self.font(size, bold)
        vis = visual(text)
        w, h = self._w(vis, font), self._h(font)
        self._reserve(h + self.px(8))
        if invert:
            pad = self.px(4)
            self.draw.rectangle(
                (self.margin, self.y, self.width - self.margin, self.y + h + 2 * pad), fill=0
            )
            self._text(((self.width - w) // 2, self.y + pad), vis, font, 255)
            self.y += h + 2 * pad
        else:
            self._text(((self.width - w) // 2, self.y), vis, font, 0)
            self.y += h

    def rule(self, dashed=True):
        self._reserve(self.px(12))
        self.y += self.px(4)
        step = self.px(8) if dashed else 1
        for x in range(self.margin, self.width - self.margin, step):
            self.draw.line(
                (
                    x,
                    self.y,
                    min(x + (step // 2 if dashed else 1), self.width - self.margin),
                    self.y,
                ),
                fill=0,
                width=max(1, self.px(1)),
            )
        self.y += self.px(8)

    def gap(self, n=6):
        self.y += self.px(n)

    def finish(self) -> Image.Image:
        cropped = self.img.crop((0, 0, self.width, self.y + self.px(10)))
        return cropped.point(lambda p: 0 if p < 160 else 255, mode="1")


def render(data: ReceiptData, paper_mm: int) -> Image.Image:
    """يعيد صورة أحادية (mode "1") بعرض 384px لورق 58مم أو 576px لورق 80مم."""
    if paper_mm not in PAPER_WIDTHS:
        raise ValueError("مقاس الورق 58 أو 80 مم فقط")
    c = _Canvas(PAPER_WIDTHS[paper_mm])

    if data.is_test:
        c.center(i18n.translate(TEST_BANNER, data.lang), size=20, bold=True, invert=True)
        c.gap()
    if data.banner:
        c.center(i18n.translate(data.banner, data.lang), size=20, bold=True, invert=True)
        c.gap()
    en = data.lang == "en"

    def tr(text: str) -> str:
        return i18n.translate(text, data.lang)

    def pair(label: str, value: str, **kw) -> None:
        # العربية: التسمية يميناً والقيمة يساراً؛ الإنجليزية بالعكس (LTR)
        if en:
            c.row(value, tr(label), **kw)
        else:
            c.row(label, value, **kw)

    c.center(data.store_name, size=28, bold=True)
    if data.title:
        c.center(tr(data.title), size=22, bold=True)
    c.gap(2)
    pair("التاريخ", data.issued_at.strftime("%Y-%m-%d  %H:%M"), size=19)
    if data.reference:
        pair("المرجع", data.reference, size=19)
    c.rule()

    for line in data.lines:
        detail = (
            line.detail
            if line.detail is not None
            else f"{qty(line.qty_milli)} × {money(line.unit_price)}"
        )
        if en:
            c.row(money(line.total), line.name, size=22, bold=True)
            c.row("", detail, size=18)
        else:
            c.row(line.name, money(line.total), size=22, bold=True)
            c.row("", detail, size=18)
        c.gap(2)
    if data.lines:
        c.rule(dashed=False)
    if data.total is not None:
        cur = CURRENCY_EN if en else CURRENCY
        pair("الإجمالي", f"{money(data.total)} {cur}", size=28, bold=True)
    for label, value in data.totals:
        if value == "":
            # عنوان قسم (مثل «خارج الدرج — لا يُعدّ»): بين فاصلين وفي الوسط
            c.rule()
            c.center(tr(label), size=19, bold=True)
            continue
        pair(label, value, size=20)
    c.rule()

    for text in data.footer_lines:
        c.center(tr(text), size=19)
    if data.is_test:
        c.center(tr(TEST_BANNER), size=18)
    c.gap(4)
    c.center(SIGNATURE_AR, size=17)
    c.center(SIGNATURE_EN, size=15)
    return c.finish()


def to_escpos(img: Image.Image) -> bytes:
    """ESC @ ثم الصورة بأمر GS v 0 (raster) ثم تغذية وقطع جزئي."""
    printer = Dummy()
    printer.image(img, impl="bitImageRaster", center=False, fragment_height=960)
    printer.cut(mode="PART", feed=True)
    return ESC_INIT + printer.output


def build_test_receipt(paper_mm: int, now: datetime | None = None) -> tuple[Image.Image, bytes]:
    from django.utils import timezone

    now = now or timezone.localtime()
    img = render(sample_test_receipt(now), paper_mm)
    return img, to_escpos(img)
