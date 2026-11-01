"""2أ.8: سيناريو بوابة المرحلة 2 آلياً بأرقام معلومة مسبقاً، مع استعادة حية."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "tests" / "_scenario_helper.py"


def _run(data_dir, *args):
    env = {"RAF_DATA_DIR": str(data_dir), "RAF_SECRETS_BACKEND": "memory", "PATH": "/usr/bin:/bin"}
    proc = subprocess.run(
        [sys.executable, str(HELPER), *args], capture_output=True, text=True, env=env, timeout=180
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


EXPECTED = {
    "sales": 1,
    "stock_qty": 14_000,  # 20 − 6
    "avg_cost": 1_000_000,
    "debt": 3_000,  # 9,000 − 4,000 نقد − 2,000 تحصيل
    "customer_cached_debt": 3_000,
    "shifts": [["SHF-000001", "closed", 11_000]],
    "rebuild_ok": True,
}


def test_vertical_path_numbers_then_live_restore(tmp_path):
    data_dir = tmp_path / "data"
    backups = tmp_path / "usb"
    first = _run(data_dir, "run", str(backups))
    archive_path = first.pop("archive")
    assert first.pop("expected_cash") == 11_000
    assert first == EXPECTED
    assert Path(archive_path).is_file() and Path(archive_path).parent == backups

    mutated = _run(data_dir, "mutate")
    assert mutated["sales"] == 2 and mutated["stock_qty"] == 10_000 and mutated["rebuild_ok"]

    restored = _run(data_dir, "restore", archive_path)
    assert (
        restored["result"] == "restored" and restored["safety_exists"] and restored["events"] == 1
    )

    after = _run(data_dir, "report")
    assert after == EXPECTED  # ما قبل التعديل تماماً
    assert not (data_dir / ".restore-staging").exists()
    assert list((data_dir / "backups").glob("safety-before-restore-*.db"))
