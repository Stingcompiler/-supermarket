"""الوسائط القابلة للإزالة (فلاشات) بمعرّف ثابت.

Windows: الرقم التسلسلي للمجلد (volume serial) عبر kernel32.
macOS:   VolumeUUID من `diskutil info -plist`.
كل اعتماد على النظام قابل للحقن (system=, runner=, api=) للاختبار.
"""

import os
import plistlib
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from ._os import MACOS, WINDOWS, current_system


@dataclass(frozen=True)
class Volume:
    id: str
    label: str
    root: str
    free_bytes: int
    total_bytes: int


Runner = Callable[[list[str]], bytes]


def _run(args: list[str]) -> bytes:
    return subprocess.run(args, capture_output=True, check=True, timeout=15).stdout


def _disk_usage(root: str) -> tuple[int, int]:
    try:
        usage = shutil.disk_usage(root)
        return usage.free, usage.total
    except OSError:
        return 0, 0


# ---------- macOS ----------


def _list_macos(runner: Runner, volumes_root: str, usage) -> list[Volume]:
    try:
        names = sorted(os.listdir(volumes_root))
    except OSError:
        return []
    found = []
    for name in names:
        root = os.path.join(volumes_root, name)
        try:
            info = plistlib.loads(runner(["diskutil", "info", "-plist", root]))
        except (subprocess.SubprocessError, OSError, plistlib.InvalidFileException, ValueError):
            continue
        if info.get("MountPoint") in (None, "/"):
            continue
        if info.get("BusProtocol") == "Disk Image":
            continue
        removable = (
            info.get("RemovableMedia") or info.get("Ejectable") or info.get("Internal") is False
        )
        if not removable:
            continue
        vol_id = info.get("VolumeUUID") or info.get("DiskUUID")
        if not vol_id:
            continue
        free, total = usage(info["MountPoint"])
        found.append(
            Volume(
                id=str(vol_id),
                label=info.get("VolumeName") or name,
                root=info["MountPoint"],
                free_bytes=free,
                total_bytes=total,
            )
        )
    return found


# ---------- Windows ----------

DRIVE_REMOVABLE = 2


class _WinApi:
    """غلاف رفيع حول kernel32؛ لا يُستورد ctypes.windll إلا على Windows."""

    def __init__(self):
        import ctypes

        self._ctypes = ctypes
        self._k32 = ctypes.windll.kernel32

    def drives(self) -> list[str]:
        mask = self._k32.GetLogicalDrives()
        return [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]

    def drive_type(self, root: str) -> int:
        return self._k32.GetDriveTypeW(root)

    def volume_info(self, root: str) -> tuple[str, int] | None:
        ct = self._ctypes
        label = ct.create_unicode_buffer(261)
        fs = ct.create_unicode_buffer(261)
        serial = ct.c_uint32()
        ok = self._k32.GetVolumeInformationW(
            root, label, 261, ct.byref(serial), None, None, fs, 261
        )
        if not ok:
            return None
        return label.value, serial.value


def _list_windows(api, usage) -> list[Volume]:
    found = []
    for root in api.drives():
        if api.drive_type(root) != DRIVE_REMOVABLE:
            continue
        info = api.volume_info(root)
        if info is None:  # قارئ بطاقات فارغ مثلاً
            continue
        label, serial = info
        free, total = usage(root)
        found.append(
            Volume(
                id=f"{serial:08X}",
                label=label or root,
                root=root,
                free_bytes=free,
                total_bytes=total,
            )
        )
    return found


# ---------- الواجهة الموحدة ----------


def list_removable(
    system: str | None = None,
    runner: Runner | None = None,
    api=None,
    volumes_root: str = "/Volumes",
    usage=None,
) -> list[Volume]:
    system = system or current_system()
    usage = usage or _disk_usage
    if system == MACOS:
        return _list_macos(runner or _run, volumes_root, usage)
    if system == WINDOWS:
        return _list_windows(api or _WinApi(), usage)
    return []


def resolve(volume_id: str, **kwargs) -> str | None:
    """المسار الحالي للوسيط بمعرّفه، أو None إن لم يكن متصلاً."""
    for vol in list_removable(**kwargs):
        if vol.id == volume_id:
            return vol.root
    return None
