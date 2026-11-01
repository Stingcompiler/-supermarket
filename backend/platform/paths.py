"""مجلد البيانات ومجلدات التطبيق.

Windows: %PROGRAMDATA%\\RafStore\\  (واحد للجهاز لكل مستخدمي Windows)
macOS:   ~/Library/Application Support/RafStore/
المتغير RAF_DATA_DIR يتجاوز ذلك (للاختبارات والتطوير).
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from ._os import LINUX, MACOS, WINDOWS, current_system, is_frozen

APP_DIR_NAME = "RafStore"
ENV_OVERRIDE = "RAF_DATA_DIR"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def base_data_dir(system: str, env: Mapping[str, str], home: str) -> PurePath:
    """حساب المسار بلا أي أثر جانبي؛ يُختبر لكل نظام بحقن القيم."""
    override = env.get(ENV_OVERRIDE)
    if override:
        return PurePath(override)
    if system == WINDOWS:
        program_data = env.get("PROGRAMDATA") or r"C:\ProgramData"
        return PureWindowsPath(program_data) / APP_DIR_NAME
    if system == MACOS:
        return PurePosixPath(home) / "Library" / "Application Support" / APP_DIR_NAME
    if system == LINUX:
        xdg = env.get("XDG_DATA_HOME") or str(PurePosixPath(home) / ".local" / "share")
        return PurePosixPath(xdg) / APP_DIR_NAME
    raise ValueError(f"نظام غير مدعوم: {system}")


def _ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    return _ensure(Path(base_data_dir(current_system(), os.environ, str(Path.home()))))


def logs_dir() -> Path:
    return _ensure(data_dir() / "logs")


def media_dir() -> Path:
    return _ensure(data_dir() / "media")


def backups_dir() -> Path:
    return _ensure(data_dir() / "backups")


def reader_dir(backup_id: str) -> Path:
    """مجلد مرحلي لنسخة مفتوحة في وضع المدير؛ المعرّف يُنظَّف من أي مسار."""
    safe = "".join(c for c in backup_id if c.isalnum() or c in "-_")
    if not safe:
        raise ValueError("معرّف نسخة غير صالح")
    return _ensure(data_dir() / "reader" / safe)


def db_path() -> Path:
    return data_dir() / "store.db"


def resource_dir() -> Path:
    """جذر الموارد المضمّنة (VERSION، الخطوط، frontend/dist)."""
    if is_frozen():
        return Path(sys._MEIPASS)
    return _REPO_ROOT
