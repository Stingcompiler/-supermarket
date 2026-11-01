"""الوحدة 1.4: platform/lock — بعمليتين فرعيتين حقيقيتين."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from backend.platform.lock import ALREADY_RUNNING_MESSAGE, AlreadyRunningError, InstanceLock

ROOT = Path(__file__).resolve().parent.parent

HOLDER = """
import sys, time
sys.path.insert(0, {root!r})
from backend.platform.lock import InstanceLock
lock = InstanceLock(__import__('pathlib').Path({d!r})).acquire()
print('held', flush=True)
time.sleep(60)
"""

TRY = """
import sys
sys.path.insert(0, {root!r})
from backend.platform.lock import InstanceLock, AlreadyRunningError
try:
    InstanceLock(__import__('pathlib').Path({d!r})).acquire()
    print('acquired')
except AlreadyRunningError as e:
    print('refused:' + str(e))
"""


def _try_in_subprocess(directory):
    out = subprocess.run(
        [sys.executable, "-c", TRY.format(root=str(ROOT), d=str(directory))],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.stdout.strip()


def test_second_process_refused_then_allowed_after_first_dies(tmp_path):
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER.format(root=str(ROOT), d=str(tmp_path))],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        result = _try_in_subprocess(tmp_path)
        assert result.startswith("refused:")
        assert ALREADY_RUNNING_MESSAGE in result
    finally:
        holder.kill()  # موت مفاجئ، لا تحرير منظَّم
        holder.wait(timeout=10)
    deadline = time.monotonic() + 5
    while (result := _try_in_subprocess(tmp_path)) != "acquired" and time.monotonic() < deadline:
        time.sleep(0.2)
    assert result == "acquired"


def test_release_allows_reacquire_in_same_process(tmp_path):
    lock = InstanceLock(tmp_path).acquire()
    assert lock.held
    with pytest.raises(AlreadyRunningError):
        InstanceLock(tmp_path).acquire()
    lock.release()
    assert not lock.held
    with InstanceLock(tmp_path) as again:
        assert again.held
    assert _try_in_subprocess(tmp_path) == "acquired"
