"""بناء حزمة النظام الحالي فقط (لا بناء متقاطع).

    uv run python build.py            # واجهة + PyInstaller + الحزمة (.dmg أو مثبّت Inno)
    uv run python build.py --smoke    # ثم اختبار دخان على المنتَج المبني (/health/)

macOS:   dist/Raf.app ثم dist/Raf-<version>.dmg بـcreate-dmg (أو hdiutil إن غاب).
Windows: dist/Raf/ ثم installer/raf.iss بـISCC (Inno Setup 6) ← installer/Output/.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from backend.platform._os import MACOS, WINDOWS, current_system  # noqa: E402

VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
DIST = ROOT / "dist"
WEBVIEW2_INSTALLER = ROOT / "installer" / "redist" / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"


def run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> None:
    print("›", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, env=env)


def which_or_fail(name: str, hint: str) -> str:
    path = shutil.which(name)
    if not path:
        sys.exit(f"الأداة {name} غير موجودة. {hint}")
    return path


def build_frontend() -> None:
    npm = which_or_fail("npm", "ثبّت Node 22 LTS أو أحدث.")
    run([npm, "ci"], cwd=ROOT / "frontend")
    run([npm, "run", "build"], cwd=ROOT / "frontend")


def build_pyinstaller(system: str) -> None:
    env = dict(os.environ, RAF_SYSTEM=system, RAF_VERSION=VERSION)
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "raf.spec",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST),
            "--workpath",
            str(ROOT / "build"),
        ],
        env=env,
    )


def package_macos() -> Path:
    app = DIST / "Raf.app"
    dmg = DIST / f"Raf-{VERSION}.dmg"
    dmg.unlink(missing_ok=True)
    tool = shutil.which("create-dmg")
    if tool:
        run(
            [
                tool,
                "--volname",
                "Raf",
                "--window-size",
                "540",
                "320",
                "--icon-size",
                "96",
                "--icon",
                "Raf.app",
                "140",
                "150",
                "--app-drop-link",
                "400",
                "150",
                "--no-internet-enable",
                str(dmg),
                str(app),
            ]
        )
    else:
        print("create-dmg غير موجود؛ يُستخدم hdiutil (brew install create-dmg للنسخة المنسّقة).")
        run(
            [
                "hdiutil",
                "create",
                "-volname",
                "Raf",
                "-srcfolder",
                str(app),
                "-ov",
                "-format",
                "UDZO",
                str(dmg),
            ]
        )
    return dmg


def package_windows() -> Path:
    if not WEBVIEW2_INSTALLER.is_file():
        sys.exit(
            "ملف WebView2 offline غير موجود: نزّل «Evergreen Standalone Installer x64» من "
            "https://developer.microsoft.com/microsoft-edge/webview2/ وضعه في "
            f"{WEBVIEW2_INSTALLER.relative_to(ROOT)}"
        )
    iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    if not Path(iscc).is_file():
        sys.exit("Inno Setup 6 غير مثبت (ISCC.exe).")
    run([iscc, f"/DAppVersion={VERSION}", str(ROOT / "installer" / "raf.iss")])
    return ROOT / "installer" / "Output" / f"RafSetup-{VERSION}.exe"


def built_executable(system: str) -> Path:
    if system == MACOS:
        return DIST / "Raf.app" / "Contents" / "MacOS" / "Raf"
    return DIST / "Raf" / "Raf.exe"


def smoke_test(system: str) -> None:
    """يشغّل المنتَج المبني (لا runserver) في وضع headless ويتحقق من /health/ والواجهة."""
    exe = built_executable(system)
    with tempfile.TemporaryDirectory(prefix="raf-smoke-") as tmp:
        tmp_path = Path(tmp)
        info, stop = tmp_path / "info.json", tmp_path / "stop"
        env = dict(os.environ, RAF_DATA_DIR=str(tmp_path / "data"))
        started = time.monotonic()
        proc = subprocess.Popen(
            [str(exe), "--headless", "--info-file", str(info), "--stop-file", str(stop)], env=env
        )
        try:
            while not (info.exists() and info.read_text()):
                if proc.poll() is not None:
                    sys.exit(f"الحزمة خرجت مبكراً بالرمز {proc.returncode}")
                if time.monotonic() - started > 60:
                    sys.exit("الحزمة لم تجهز خلال 60 ثانية")
                time.sleep(0.2)
            ready = time.monotonic() - started
            data = json.loads(info.read_text())
            with urllib.request.urlopen(data["base_url"] + "/health/", timeout=5) as r:
                health = json.loads(r.read())
            assert health["db_ok"] and health["app_version"] == VERSION, health
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
            with opener.open(f"{data['base_url']}/?boot={data['boot']}", timeout=5) as r:
                page = r.read().decode()
            assert "مدعوم من ستينج سيستم" in page
            assert (tmp_path / "data" / "store.db").is_file()
        finally:
            stop.touch()
            code = proc.wait(timeout=30)
        assert code == 0, f"رمز الخروج {code}"
        print(f"اختبار الدخان ناجح: جاهز خلال {ready:.1f} ث، /health/ سليم، الإغلاق نظيف.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", help="اختبار دخان بعد البناء")
    parser.add_argument("--smoke-only", action="store_true", help="اختبار الدخان دون إعادة البناء")
    parser.add_argument("--skip-package", action="store_true", help="بلا .dmg/مثبّت")
    args = parser.parse_args()

    system = current_system()
    if system not in (MACOS, WINDOWS):
        sys.exit("البناء مدعوم على macOS وWindows فقط.")
    if args.smoke_only:
        smoke_test(system)
        return
    build_frontend()
    build_pyinstaller(system)
    if not args.skip_package:
        out = package_macos() if system == MACOS else package_windows()
        print("الحزمة:", out)
    if args.smoke:
        smoke_test(system)


if __name__ == "__main__":
    main()
