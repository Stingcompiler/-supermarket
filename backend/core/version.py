"""مصدر واحد للإصدار: ملف VERSION في الجذر (أو في حزمة PyInstaller)."""

from functools import cache

from backend.platform.paths import resource_dir

# يُرفع عند كل تغيير في مخطط البيانات يمس النسخ الاحتياطي (يُسجَّل في manifest لاحقاً).
SCHEMA_VERSION = 1


@cache
def app_version() -> str:
    return (resource_dir() / "VERSION").read_text(encoding="utf-8").strip()
