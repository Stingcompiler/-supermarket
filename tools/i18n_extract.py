"""يجمع كل نص عربي ثابت من شيفرة الخادم إلى `backend/core/locale/en.json`.

    uv run python tools/i18n_extract.py          # يضيف الجديد بترجمة فارغة ويحذف ما لم يعد موجوداً
    uv run python tools/i18n_extract.py --check  # يفشل إن وُجد نص بلا ترجمة (يستعمله الاختبار)

النصوص الثابتة → `exact`. f-strings → `templates` بعناصر `{0}`, `{1}`… بترتيب ظهورها.
تُستثنى docstrings والترحيلات. التعليقات لا تدخل AST أصلاً.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
CATALOG = BACKEND / "core" / "locale" / "en.json"
ARABIC = re.compile(r"[؀-ۿ]")
# نصوص لا تُترجم (اسم المنتج والتوقيع لهما ثوابتهما الإنجليزية الخاصة)
SKIP = {"رفّ لإدارة المتاجر", "مدعوم من ستينج سيستم"}


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _template(node: ast.JoinedStr) -> str | None:
    out, n = [], 0
    for part in node.values:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            out.append(part.value.replace("{", "{{").replace("}", "}}"))
        else:
            out.append(f"{{{n}}}")
            n += 1
    text = "".join(out)
    return text if ARABIC.search(text) else None


def collect() -> tuple[set[str], set[str]]:
    exact: set[str] = set()
    templates: set[str] = set()
    for path in sorted(BACKEND.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = _docstring_nodes(tree)
        inside_fstring: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                for part in node.values:
                    inside_fstring.add(id(part))
                tpl = _template(node)
                if tpl:
                    if "{0}" in tpl:
                        templates.add(tpl.replace("{{", "{").replace("}}", "}"))
                    else:
                        exact.add(tpl.replace("{{", "{").replace("}}", "}"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docs
                and id(node) not in inside_fstring
                and ARABIC.search(node.value)
                and node.value not in SKIP
            ):
                exact.add(node.value)
    return exact, templates


def load() -> dict:
    try:
        return json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main(argv: list[str]) -> int:
    exact, templates = collect()
    cat = load()
    old_exact, old_tpl = cat.get("exact", {}), cat.get("templates", {})
    new = {
        "exact": {k: old_exact.get(k, "") for k in sorted(exact)},
        "templates": {k: old_tpl.get(k, "") for k in sorted(templates)},
    }
    missing = [k for sec in new.values() for k, v in sec.items() if not v]
    if "--check" in argv:
        added = (exact - set(old_exact)) | (templates - set(old_tpl))
        stale = (set(old_exact) - exact) | (set(old_tpl) - templates)
        for k in sorted(added):
            print(f"NEW (not in catalog): {k}")
        for k in missing:
            if k not in added:
                print(f"UNTRANSLATED: {k}")
        for k in sorted(stale):
            print(f"STALE (harmless): {k}")
        return 1 if (missing or added) else 0
    CATALOG.parent.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        f"exact={len(new['exact'])} templates={len(new['templates'])} untranslated={len(missing)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
