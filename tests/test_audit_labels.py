"""كل إجراء يسجّله الخادم في سجل العمليات له اسم مقروء في الواجهة (frontend/src/auditText.ts)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALL = re.compile(r"\b(?:audit|record)\(\s*[^,()]+,\s*\"([a-z_]+(?:\.[a-z_]+)+)\"", re.S)


def test_every_recorded_action_has_a_readable_label():
    actions = set()
    for path in (ROOT / "backend").rglob("*.py"):
        if "migrations" in path.parts:
            continue
        actions |= set(CALL.findall(path.read_text(encoding="utf-8")))
    labels = (ROOT / "frontend/src/auditText.ts").read_text(encoding="utf-8")
    missing = sorted(a for a in actions if f'"{a}":' not in labels)
    assert len(actions) > 40
    assert missing == [], missing
