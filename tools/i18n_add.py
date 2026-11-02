"""يضيف ترجمات إلى كتالوج الخادم بعد `i18n_extract.py`: python tools/i18n_add.py file.json

الملف: {"exact": {ar: en}, "templates": {ar: en}}. المفاتيح يجب أن تكون موجودة في الكتالوج.
"""

import json
import sys
from pathlib import Path

CATALOG = Path(__file__).resolve().parent.parent / "backend" / "core" / "locale" / "en.json"


def main(path: str) -> int:
    add = json.loads(Path(path).read_text(encoding="utf-8"))
    cat = json.loads(CATALOG.read_text(encoding="utf-8"))
    for sec in ("exact", "templates"):
        for k, v in (add.get(sec) or {}).items():
            if k not in cat[sec]:
                print(f"unknown {sec} key: {k}")
                return 1
            cat[sec][k] = v
    CATALOG.write_text(json.dumps(cat, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
