"""إرسال بايتات خام (ESC/POS) إلى الطابعة.

Windows: RAW spooler عبر pywin32.
macOS:   طابور CUPS خام `lp -d <queue> -o raw`.
بديل file: معرّف `file:<مجلد>` يكتب البايتات إلى ملف (للاختبار والتشخيص)؛
يظهر في القائمة إن ضُبط RAF_PRINT_FILE_DIR.
"""

import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ._os import MACOS, WINDOWS, current_system

FILE_PREFIX = "file:"
ENV_FILE_DIR = "RAF_PRINT_FILE_DIR"


class PrintError(RuntimeError):
    pass


@dataclass(frozen=True)
class Printer:
    id: str
    name: str
    kind: str  # "system" | "file"


Runner = Callable[..., subprocess.CompletedProcess]


def _file_printers() -> list[Printer]:
    directory = os.environ.get(ENV_FILE_DIR)
    if not directory:
        return []
    return [Printer(id=FILE_PREFIX + directory, name="ملف (اختبار)", kind="file")]


def _list_macos(runner: Runner) -> list[Printer]:
    try:
        proc = runner(["lpstat", "-e"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    names = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    return [Printer(id=n, name=n.replace("_", " "), kind="system") for n in names]


def _list_windows() -> list[Printer]:
    import win32print

    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    return [
        Printer(id=p[2], name=p[2], kind="system") for p in win32print.EnumPrinters(flags, None, 1)
    ]


def list_printers(system: str | None = None, runner: Runner | None = None) -> list[Printer]:
    system = system or current_system()
    printers: list[Printer] = []
    if system == MACOS:
        printers = _list_macos(runner or subprocess.run)
    elif system == WINDOWS:
        printers = _list_windows()
    return printers + _file_printers()


def _send_file(directory: str, data: bytes) -> str:
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"receipt-{time.strftime('%Y%m%d-%H%M%S')}-{time.monotonic_ns()}.bin"
    path.write_bytes(data)
    return str(path)


def _send_macos(queue: str, data: bytes, runner: Runner) -> str:
    try:
        proc = runner(["lp", "-d", queue, "-o", "raw"], input=data, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PrintError(f"تعذر تشغيل lp: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip() if proc.stderr else ""
        raise PrintError(err or f"lp أعاد الرمز {proc.returncode}")
    return proc.stdout.decode("utf-8", "replace").strip() if proc.stdout else queue


def _send_windows(printer_name: str, data: bytes) -> str:
    import pywintypes
    import win32print

    try:
        handle = win32print.OpenPrinter(printer_name)
        try:
            job = win32print.StartDocPrinter(handle, 1, ("Raf receipt", None, "RAW"))
            try:
                win32print.StartPagePrinter(handle)
                win32print.WritePrinter(handle, data)
                win32print.EndPagePrinter(handle)
            finally:
                win32print.EndDocPrinter(handle)
        finally:
            win32print.ClosePrinter(handle)
    except pywintypes.error as exc:
        raise PrintError(f"{exc.strerror} ({exc.winerror})") from exc
    return f"job {job}"


def send_raw(
    printer_id: str, data: bytes, system: str | None = None, runner: Runner | None = None
) -> str:
    """يرسل البايتات ويعيد وصفاً للنتيجة (مسار الملف أو رقم المهمة). يرفع PrintError عند الفشل."""
    if not data:
        raise PrintError("لا بيانات للطباعة")
    if printer_id.startswith(FILE_PREFIX):
        try:
            return _send_file(printer_id[len(FILE_PREFIX) :], data)
        except OSError as exc:
            raise PrintError(str(exc)) from exc
    system = system or current_system()
    if system == MACOS:
        return _send_macos(printer_id, data, runner or subprocess.run)
    if system == WINDOWS:
        return _send_windows(printer_id, data)
    raise PrintError("الطباعة المباشرة غير مدعومة على هذا النظام")
