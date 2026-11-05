"""نقطة الدخول الوحيدة لرفّ.

التسلسل: قفل مجلد البيانات → سر إقلاع لهذا التشغيل → migrate → Waitress في خيط على
منفذ حر في 127.0.0.1 → انتظار /health/ (حتى 15 ثانية) → نافذة pywebview على
/?boot=<secret>. الإغلاق: منع الكتابة الجديدة → إيقاف Waitress بعد إكمال الطلبات
الجارية → نقطة تفتيش WAL → تحرير القفل.

--headless: نفس التسلسل بلا نافذة (للاختبارات واختبار الدخان على الحزمة المبنية).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

if not getattr(sys, "frozen", False):
    # جذر المستودع فقط على sys.path (لا backend/؛ انظر DECISIONS.md D-005).
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from backend.core import runtime  # noqa: E402
from backend.core.branding import PRODUCT_NAME, SIGNATURE_AR  # noqa: E402
from backend.platform import paths  # noqa: E402
from backend.platform.lock import AlreadyRunningError, InstanceLock  # noqa: E402

HOST = "127.0.0.1"
HEALTH_TIMEOUT_S = 15
EXIT_OK, EXIT_ALREADY_RUNNING, EXIT_BACKEND_FAILED = 0, 2, 3

log = logging.getLogger("raf.launcher")


# ---------- أجزاء قابلة للاختبار ----------


def pick_free_port(host: str = HOST) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


class Stopwatch:
    """قياس مراحل الإقلاع في اللوق (بوابة الثماني ثوانٍ)."""

    def __init__(self):
        self.t0 = time.monotonic()

    def mark(self, stage: str) -> None:
        log.info("startup %-18s %6.0f ms", stage, (time.monotonic() - self.t0) * 1000)


class LocalServer:
    def __init__(self, app, port: int, host: str = HOST, threads: int = 4):
        from waitress import create_server

        self.host, self.port = host, port
        self._server = create_server(app, host=host, port=port, threads=threads)
        self._thread = threading.Thread(target=self._server.run, name="waitress", daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> LocalServer:
        self._thread.start()
        return self

    def stop(self, timeout: float = 10) -> None:
        """يُكمل الطلبات الجارية ثم يغلق المقابس وينهي حلقة Waitress."""
        from waitress import wasyncore

        self._server.task_dispatcher.shutdown(cancel_pending=False, timeout=timeout)
        if not self._thread.is_alive():
            return
        # إغلاق المقابس من داخل حلقة Waitress نفسها (الإغلاق من خيط آخر يكسر select).
        server_map = self._server._map
        self._server.trigger.pull_trigger(lambda: wasyncore.close_all(server_map))
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning("waitress loop did not exit within %ss; forcing close", timeout)
            wasyncore.close_all(server_map)
            self._thread.join(2)


def wait_for_health(base_url: str, timeout: float = HEALTH_TIMEOUT_S) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/health/", timeout=2) as resp:
                body = json.loads(resp.read())
                if resp.status == 200 and body.get("db_ok"):
                    return body
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(0.1)
    return None


def start_backend(watch: Stopwatch) -> tuple[LocalServer, str]:
    """يهيئ Django ويطبق الترحيلات ويشغّل Waitress. يعيد الخادم وسر الإقلاع."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.config.settings")
    import django
    from django.core.management import call_command

    secret = secrets.token_urlsafe(32)
    runtime.set_boot_secret(secret)
    django.setup()
    watch.mark("django.setup")
    from backend.core.upgrade import UpgradeError, migrate_with_safety
    from backend.core.version import app_version

    try:
        # تحديث يدوي: نسخة أمان قبل أي ترحيل معلّق، ورجوع كامل إن فشل
        upgrade = migrate_with_safety(
            lambda: call_command("migrate", interactive=False, verbosity=0), app_version()
        )
    except UpgradeError as exc:
        raise RuntimeError(str(exc)) from exc
    log.info("database: %s", upgrade["result"])
    watch.mark("migrate")

    from django.core.wsgi import get_wsgi_application

    server = LocalServer(get_wsgi_application(), pick_free_port()).start()
    watch.mark("waitress.start")
    if wait_for_health(server.base_url) is None:
        server.stop(timeout=2)
        raise RuntimeError("الخادم المحلي لم يستجب خلال 15 ثانية")
    watch.mark("health.ok")
    from backend.alerts import scheduler as alert_scheduler

    alert_scheduler.start_global()  # فحص تعويضي فوري ثم دوري أثناء التشغيل فقط
    return server, secret


def shutdown(server: LocalServer | None, lock: InstanceLock) -> None:
    runtime.stop_accepting_writes()
    try:
        if server is not None:
            from backend.alerts import scheduler as alert_scheduler

            alert_scheduler.stop_global()
            server.stop()
        _checkpoint_database()
    finally:
        lock.release()
        log.info("shutdown complete")


def _checkpoint_database() -> None:
    if runtime.switching() or runtime.restart_required():
        # استعادة لم تكتمل: ما في مكان القاعدة قد يكون نسخة الأمان بجوار سجل WAL القاعدة القديمة،
        # ونقطة الحفظ تدمج ذلك السجل فيها فيضيع من القديمة. لا اتصال؛ التشغيل التالي يستكمل (5-V1)
        log.warning("restore not finished; WAL checkpoint skipped on shutdown")
        return
    try:
        from django.db import connection, connections

        with connection.cursor() as cur:
            cur.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connections.close_all()
    except Exception:  # الإغلاق يكمل حتى لو تعذرت نقطة التفتيش
        log.exception("wal checkpoint failed")


# ---------- التشغيل ----------


def _setup_logging() -> None:
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(
        paths.logs_dir() / "launcher.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    # على مسجّل launcher نفسه: إعداد LOGGING في Django يستبدل معالجات الجذر عند setup().
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def _page(title: str, body: str, *, loading: bool = False) -> str:
    """صفحة ما قبل الواجهة (تحميل/خطأ) بأسلوب البوستر (وثيقة التصميم 7.2) بلا موارد خارجية.

    النص يُهرَّب دائماً: رسالة الخطأ قد تحوي أي محارف.
    """
    import html as _html

    from backend.core.version import app_version

    try:
        version = f"v{app_version()}"
    except OSError:
        version = ""
    bar = '<div class="track"><div class="bar"></div></div>' if loading else ""
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<style>html,body{{height:100%;margin:0}}body{{background:#0b0f14;color:#fff;overflow:hidden;
font-family:system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;
justify-content:center;gap:14px;text-align:center;position:relative}}
.glow{{position:fixed;width:520px;height:520px;inset-inline-start:-120px;top:-140px;
background:radial-gradient(circle,#b4f03c 0%,transparent 62%);opacity:.18;filter:blur(40px)}}
.word{{position:fixed;inset-inline-end:-40px;bottom:-120px;font-size:380px;font-weight:700;
opacity:.05;filter:blur(3px);line-height:1}}
h1{{margin:0;font-size:clamp(28px,5vw,48px);text-shadow:4px 4px 0 rgba(180,240,60,.35);z-index:1}}
p{{margin:0;color:#94a3b8;max-width:560px;z-index:1;overflow-wrap:anywhere}}
.c{{position:fixed;font-size:11px;color:#94a3b8;letter-spacing:.4px}}
.ts{{top:12px;inset-inline-start:16px}}.te{{top:12px;inset-inline-end:16px}}
.bs{{bottom:12px;inset-inline-start:16px}}.be{{bottom:12px;inset-inline-end:16px}}
.track{{width:220px;height:6px;border-radius:3px;background:rgba(255,255,255,.08);
overflow:hidden;position:relative;z-index:1}}
.bar{{position:absolute;width:35%;height:100%;background:#b4f03c;border-radius:3px;
animation:s 1.4s ease-in-out infinite}}@keyframes s{{from{{inset-inline-start:-35%}}
to{{inset-inline-start:100%}}}}@media (prefers-reduced-motion:reduce){{.bar{{animation:none;
width:100%;opacity:.4}}}}
</style></head><body><div class="glow"></div><div class="word">رفّ</div>
<h1>{_html.escape(title)}</h1><p>{_html.escape(body)}</p>{bar}
<span class="c ts" dir="ltr">{_html.escape(version)}</span>
<span class="c te" dir="ltr">RAF · STORE MANAGEMENT</span>
<span class="c bs">يعمل دون إنترنت</span><span class="c be">{_html.escape(SIGNATURE_AR)}</span>
</body></html>"""


class JsApi:
    """ما تستدعيه الواجهة من نافذة النظام (window.pywebview.api). لا يكتب بيانات تجارية."""

    def __init__(self):
        self.window = None

    def choose_backup_file(self):
        import webview

        if self.window is None:
            return None
        result = self.window.create_file_dialog(
            webview.FileDialog.OPEN, file_types=("Raf backup (*.rafbackup)", "All files (*.*)")
        )
        return result[0] if result else None


def run_window(lock: InstanceLock, watch: Stopwatch) -> int:
    import webview

    # تصدير CSV للتقارير يُنزَّل كملف عبر نافذة الحفظ في النظام
    webview.settings["ALLOW_DOWNLOADS"] = True
    api = JsApi()
    window = webview.create_window(
        PRODUCT_NAME,
        html=_page(PRODUCT_NAME, "جارٍ تجهيز بيانات المتجر…", loading=True),
        width=1366,
        height=768,
        min_size=(1280, 720),
        js_api=api,
    )
    api.window = window
    watch.mark("window.created")
    state: dict = {"server": None, "code": EXIT_OK}

    def on_closing():
        runtime.stop_accepting_writes()  # لا كتابة جديدة من لحظة طلب الإغلاق

    window.events.closing += on_closing

    def boot():
        try:
            server, secret = start_backend(watch)
        except Exception as exc:
            log.exception("backend failed to start")
            state["code"] = EXIT_BACKEND_FAILED
            window.load_html(_page("تعذر تشغيل الخادم المحلي", str(exc)))
            return
        state["server"] = server
        window.load_url(f"{server.base_url}/?boot={secret}")
        watch.mark("window.load_url")

    try:
        webview.start(boot, private_mode=True)
    finally:
        shutdown(state["server"], lock)
    return state["code"]


def run_headless(
    lock: InstanceLock, watch: Stopwatch, info_file: str | None, stop_file: str | None
) -> int:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    server = None
    try:
        server, secret = start_backend(watch)
        info = json.dumps({"base_url": server.base_url, "boot": secret, "pid": os.getpid()})
        if info_file:
            Path(info_file).write_text(info, encoding="utf-8")
        if sys.stdout:
            print(info, flush=True)
        while not stop.wait(0.2):
            if stop_file and Path(stop_file).exists():
                break
        return EXIT_OK
    except RuntimeError:
        log.exception("backend failed to start")
        return EXIT_BACKEND_FAILED
    finally:
        shutdown(server, lock)


def _report_already_running(message: str, headless: bool) -> None:
    if sys.stderr:
        print(message, file=sys.stderr, flush=True)
    if headless:
        return
    try:
        import webview

        webview.create_window(
            PRODUCT_NAME, html=_page(PRODUCT_NAME, message), width=520, height=260, resizable=False
        )
        webview.start()
    except Exception:
        log.exception("could not show already-running message")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="raf")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--info-file")
    parser.add_argument("--stop-file")
    args = parser.parse_args(argv)

    _setup_logging()
    watch = Stopwatch()
    lock = InstanceLock()
    try:
        lock.acquire()
    except AlreadyRunningError as exc:
        log.warning("second instance refused")
        _report_already_running(str(exc), args.headless)
        return EXIT_ALREADY_RUNNING
    watch.mark("lock")
    if args.headless:
        return run_headless(lock, watch, args.info_file, args.stop_file)
    return run_window(lock, watch)


if __name__ == "__main__":
    sys.exit(main())
