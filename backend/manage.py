#!/usr/bin/env python
"""أداة Django الإدارية. تُشغَّل من الجذر: `uv run python backend/manage.py <cmd>`."""

import os
import sys
from pathlib import Path

# مجلد backend/ يجب ألا يكون على sys.path (يظلّل مكتبة platform القياسية؛ D-005).
_ROOT = Path(__file__).resolve().parent.parent
sys.path[0] = str(_ROOT)


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
