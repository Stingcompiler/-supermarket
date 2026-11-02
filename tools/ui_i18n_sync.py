"""يحافظ على en.json بنفس مفاتيح ar.json وترتيبها: python tools/ui_i18n_sync.py [ترجمات.json]

دون ملف: يطبع المفاتيح الناقصة. مع ملف {key: english}: يضيفها ويعيد الترتيب كما في ar.json.
"""

import json
import sys
from pathlib import Path

I18N = Path(__file__).resolve().parent.parent / "frontend" / "src" / "i18n"


def main(argv: list[str]) -> int:
    ar = json.loads((I18N / "ar.json").read_text(encoding="utf-8"))
    en = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
    if argv:
        en.update(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    missing = [k for k in ar if not en.get(k)]
    ordered = {k: en[k] for k in ar if k in en}
    (I18N / "en.json").write_text(
        json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for k in missing:
        print(f"MISSING {k}: {ar[k]}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
