"""مصدر واحد للإصدار: ملف VERSION في الجذر (أو في حزمة PyInstaller)، ورقم المخطط من الترحيلات."""

import os
import pkgutil
import re
from functools import cache

from backend.platform.paths import resource_dir

_MIGRATION = re.compile(r"^\d{4}_")


def _count_migrations() -> int:
    """عدد ترحيلات تطبيقات `backend.*`: يرتفع آلياً مع كل ترحيل جديد، فلا يُنسى رفعه يدوياً.

    دون استيراد الحزم (لا Django هنا): يمرّ على `backend/<app>/migrations` بالمسار فقط؛ يعمل مع
    PyInstaller لأن `pkgutil.iter_modules` يدعم مساراته المجمّدة.
    """
    import backend

    total = 0
    for pkg in pkgutil.iter_modules(backend.__path__):
        if not pkg.ispkg:
            continue
        for root in backend.__path__:
            migrations = os.path.join(root, pkg.name, "migrations")
            total += sum(1 for m in pkgutil.iter_modules([migrations]) if _MIGRATION.match(m.name))
    return total


# يُسجَّل في manifest كل نسخة؛ نسخة من مخطط أحدث تُرفض حتى يُحدَّث التطبيق.
SCHEMA_VERSION = _count_migrations()


@cache
def app_version() -> str:
    return (resource_dir() / "VERSION").read_text(encoding="utf-8").strip()
