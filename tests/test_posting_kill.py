"""قتل العملية أثناء اعتماد بيع: لا فاتورة نصفية ولا حركة مخزون منفصلة (أمر العمل القسم 11)."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "tests" / "_kill_helper.py"


def _run(cmd, data_dir):
    env = {
        "RAF_DATA_DIR": str(data_dir),
        "RAF_SECRETS_BACKEND": "memory",
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        [sys.executable, str(HELPER), cmd], capture_output=True, text=True, env=env, timeout=120
    )


def test_kill_before_commit_leaves_no_partial_sale(tmp_path):
    data_dir = tmp_path / "data"
    assert _run("setup", data_dir).returncode == 0, _run("setup", data_dir).stderr
    killed = _run("kill", data_dir)
    assert killed.returncode == 9, killed.stderr

    before = json.loads(_run("report", data_dir).stdout)
    assert before == {"sales": 0, "movements": 0, "idempotency": 0, "qty": 10_000}, before

    posted = _run("post", data_dir)
    assert posted.returncode == 0, posted.stderr
    assert json.loads(posted.stdout.strip().splitlines()[-1]) == {"replayed": False}
    after = json.loads(_run("report", data_dir).stdout)
    assert after == {"sales": 1, "movements": 1, "idempotency": 1, "qty": 7_000}, after
