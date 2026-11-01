"""فحوص ثابتة على الشيفرة (DECISIONS.md D-008)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = ROOT / "backend" / "platform"
SCANNED = [ROOT / "backend", ROOT / "launcher", ROOT / "build.py"]


def _python_files():
    for base in SCANNED:
        if base.is_file():
            yield base
        elif base.is_dir():
            yield from base.rglob("*.py")


def test_no_os_checks_outside_platform():
    pattern = re.compile(r"sys\.platform|platform\.system\(|os\.name\s*==")
    offenders = [
        f"{p.relative_to(ROOT)}:{i}"
        for p in _python_files()
        if not p.is_relative_to(PLATFORM)
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == [], "فحص نظام التشغيل خارج backend/platform/: " + ", ".join(offenders)


def test_no_float_or_decimal_fields_in_models():
    pattern = re.compile(r"\b(FloatField|DecimalField)\b")
    offenders = [
        f"{p.relative_to(ROOT)}:{i}"
        for p in (ROOT / "backend").rglob("models.py")
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    offenders += [
        f"{p.relative_to(ROOT)}"
        for p in (ROOT / "backend").rglob("models/*.py")
        if pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == [], "حقول float/Decimal للمبالغ ممنوعة: " + ", ".join(offenders)


def test_product_name_defined_once():
    hits = [
        p.relative_to(ROOT)
        for p in (ROOT / "backend").rglob("*.py")
        if re.search(r"^PRODUCT_NAME\s*=", p.read_text(encoding="utf-8"), re.M)
    ]
    assert [str(h) for h in hits] == ["backend/core/branding.py"]
