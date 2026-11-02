"""المرحلة 7، الدفعة 1: تباين أزواج الرموز (وثيقة التصميم 10: 4.5:1 للنص العادي)."""

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parent.parent / "frontend/src/styles/tokens.css").read_text(
    encoding="utf-8"
)


def _block(selector: str) -> dict:
    i = CSS.index(selector)
    s = CSS.index("{", i)
    e = CSS.index("}", s)
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", CSS[s:e]))


def _lum(h: str) -> float:
    c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a: str, b: str) -> float:
    x, y = _lum(a), _lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


LIGHT = _block(":root,")
DARK = {**LIGHT, **_block('[data-theme="dark"] {')}
PAIRS = [
    ("text-primary", "canvas"),
    ("text-primary", "surface"),
    ("text-secondary", "surface"),
    ("text-secondary", "canvas"),
    ("text-muted", "surface"),
    ("on-primary", "primary"),
    ("primary-ink", "primary-soft"),
    ("primary", "surface"),
    ("success-ink", "success-bg"),
    ("warning-ink", "warning-bg"),
    ("danger-ink", "danger-bg"),
    ("danger-text", "surface"),
]
# قيم الثيم الفاتح هذه منصوصة في وثيقة التصميم 7.1 وتقل عن 4.5:1: تعارض داخل المواصفة
# أبقاها المالك بقرار مكتوب (DECISIONS D-110، 2026-11-02). لا تُضاف استثناءات أخرى دون قرار مكتوب.
SPEC_CONFLICTS = {
    ("light", "text-muted", "surface"),
    ("light", "on-primary", "primary"),
    ("light", "primary", "surface"),
}


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("fg, bg", PAIRS)
def test_text_contrast(theme, fg, bg):
    tokens = LIGHT if theme == "light" else DARK
    r = ratio(tokens[fg], tokens[bg])
    if (theme, fg, bg) in SPEC_CONFLICTS:
        assert r >= 2.5, f"{theme} {fg}/{bg} = {r:.2f}"
    else:
        assert r >= 4.5, f"{theme} {fg}/{bg} = {r:.2f}"


def test_fixed_white_text_readable_on_strong_surfaces():
    # شريط الوردية (أغمق طرفي التدرج في الثيمين) وشارة العدد الحمراء
    for theme in (LIGHT, DARK):
        assert ratio(theme["on-strong"], theme["danger-dot"]) >= 3  # شارة صغيرة عريضة الخط
    for stop in ("#1e293b", "#0f3b5c", "#0d131a", "#12302a"):
        assert ratio("#ffffff", stop) >= 4.5


def test_dark_theme_overrides_every_surface_and_text_token():
    dark_only = _block('[data-theme="dark"] {')
    for name in (
        "canvas",
        "surface",
        "surface-subtle",
        "border",
        "text-primary",
        "text-secondary",
        "text-muted",
        "primary",
        "on-primary",
        "danger-text",
    ):
        assert name in dark_only, name
