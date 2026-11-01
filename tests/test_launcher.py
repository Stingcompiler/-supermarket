"""الوحدة 1.10: launcher فعلياً في عملية فرعية (--headless) على مجلد بيانات مؤقت."""

import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

import pytest

from backend.platform.lock import InstanceLock

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "launcher" / "main.py"


def test_pick_free_port_is_bindable():
    sys.path.insert(0, str(ROOT))
    from launcher.main import pick_free_port

    port = pick_free_port()
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def _spawn(data_dir, info, stop, extra_env=None):
    env = {"RAF_DATA_DIR": str(data_dir), "RAF_SECRETS_BACKEND": "memory", "PATH": "/usr/bin:/bin"}
    env.update(extra_env or {})
    return subprocess.Popen(
        [
            sys.executable,
            str(MAIN),
            "--headless",
            "--info-file",
            str(info),
            "--stop-file",
            str(stop),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )


def _wait_info(info, proc, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if info.exists() and info.read_text():
            return json.loads(info.read_text())
        if proc.poll() is not None:
            pytest.fail(f"launcher exited early: {proc.stderr.read().decode()}")
        time.sleep(0.1)
    pytest.fail("launcher did not report readiness")


def _status(opener, url, data=None):
    try:
        with opener.open(url, data=data, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


@pytest.fixture
def running(tmp_path):
    data_dir, info, stop = tmp_path / "data", tmp_path / "info.json", tmp_path / "stop"
    proc = _spawn(data_dir, info, stop)
    try:
        yield data_dir, _wait_info(info, proc), proc, stop
    finally:
        stop.touch()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_end_to_end_secret_lock_and_clean_shutdown(running, tmp_path):
    data_dir, info, proc, stop = running
    base = info["base_url"]
    assert base.startswith("http://127.0.0.1:")
    plain = urllib.request.build_opener(NoRedirect)

    # الصحة بلا مصادقة، وقاعدة البيانات في مجلد البيانات
    code, body = _status(plain, base + "/health/")
    assert code == 200
    health = json.loads(body)
    assert health["db_ok"] is True and Path(health["data_dir"]) == data_dir
    assert (data_dir / "store.db").is_file()

    # بلا سر أو بسر خاطئ: 403
    assert _status(plain, base + "/")[0] == 403
    assert _status(plain, base + "/?boot=wrong")[0] == 403
    assert _status(plain, base + "/api/print-test/", data=b"{}")[0] == 403

    # السر يُستبدل بكوكي جلسة
    jar = CookieJar()
    authed = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)
    code, _ = _status(authed, f"{base}/?boot={info['boot']}")
    assert code == 302
    assert any(c.name == "raf_session" for c in jar)
    assert _status(authed, base + "/api/printers/")[0] == 200

    # نسخة ثانية على نفس المجلد تُرفض برسالة واضحة
    second = _spawn(data_dir, tmp_path / "info2.json", tmp_path / "stop2")
    out, err = second.communicate(timeout=30)
    assert second.returncode == 2
    assert "يعمل بالفعل" in err.decode()

    # الإغلاق السليم يحرر القفل ويوقف الخادم
    stop.touch()
    assert proc.wait(timeout=20) == 0
    with InstanceLock(data_dir):
        pass
    with pytest.raises(OSError):
        urllib.request.urlopen(base + "/health/", timeout=2)
    assert (
        not (data_dir / "store.db-wal").exists() or (data_dir / "store.db-wal").stat().st_size == 0
    )


def test_startup_stages_logged(running):
    data_dir, *_ = running
    log = (data_dir / "logs" / "launcher.log").read_text(encoding="utf-8")
    for stage in ("lock", "migrate", "health.ok"):
        assert f"startup {stage}" in log
