"""ترجمة رسائل الخادم إلى الإنجليزية (أمر العمل 9؛ المرحلة 6).

الرسائل تُكتب بالعربية في الشيفرة (المصدر)، والكتالوج `locale/en.json` يحمل ترجمتها:
- `exact`: نص ثابت → ترجمته.
- `templates`: قالب f-string بعناصر `{0}`, `{1}`… → قالب إنجليزي بنفس العناصر.

تُترجم حقول الرسائل فقط (`MESSAGE_KEYS`) لا بيانات المستخدم. نص بلا ترجمة يبقى عربياً.
`tools/i18n_extract.py` يجمع النصوص من الشيفرة، واختبار يفرض ألا يبقى نص بلا ترجمة.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parent / "locale" / "en.json"
MESSAGE_KEYS = frozenset({"detail", "role_label", "scope_label", "rule_name", "error_detail"})
LANGS = ("ar", "en")
_PLACEHOLDER = re.compile(r"\{(\d+)\}")


@cache
def _catalog() -> tuple[dict, list[tuple[re.Pattern, str]]]:
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    exact = {k: v for k, v in (raw.get("exact") or {}).items() if v}
    compiled = []
    # الأطول أولاً حتى لا يلتقط قالب عام ما يخص قالباً أدق
    for ar, en in sorted((raw.get("templates") or {}).items(), key=lambda kv: -len(kv[0])):
        if not en:
            continue
        parts = _PLACEHOLDER.split(ar)
        pattern = "".join(
            re.escape(p) if i % 2 == 0 else f"(?P<g{p}>.*?)" for i, p in enumerate(parts)
        )
        compiled.append((re.compile(f"^{pattern}$", re.DOTALL), en))
    return exact, compiled


def reload() -> None:
    _catalog.cache_clear()


def translate(text: str, lang: str) -> str:
    if lang != "en" or not isinstance(text, str) or not text:
        return text
    exact, templates = _catalog()
    if text in exact:
        return exact[text]
    for pattern, en in templates:
        m = pattern.match(text)
        if m:
            groups = {k[1:]: translate(v, lang) for k, v in m.groupdict().items()}
            return _PLACEHOLDER.sub(lambda g, gr=groups: gr.get(g.group(1), ""), en)
    return text


def translate_payload(data, lang: str):
    """يمر على JSON ويترجم قيم مفاتيح الرسائل فقط."""
    if lang != "en":
        return data
    if isinstance(data, dict):
        return {
            k: (
                translate(v, lang)
                if k in MESSAGE_KEYS and isinstance(v, str)
                else translate_payload(v, lang)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [translate_payload(v, lang) for v in data]
    return data
