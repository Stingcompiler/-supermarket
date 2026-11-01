"""النقطة الوحيدة في المستودع التي تقرأ نظام التشغيل."""

import sys

WINDOWS = "windows"
MACOS = "macos"
LINUX = "linux"  # للتطوير والاختبار فقط؛ ليس هدفاً للتوزيع


def current_system() -> str:
    if sys.platform == "win32":
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX


def is_frozen() -> bool:
    """هل نعمل من حزمة PyInstaller؟"""
    return bool(getattr(sys, "frozen", False))
