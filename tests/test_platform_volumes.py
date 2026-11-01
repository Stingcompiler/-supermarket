"""الوحدة 1.6: platform/volumes بمحاكاة مخرجات النظامين."""

import plistlib

from backend.platform import volumes
from backend.platform._os import LINUX, MACOS, WINDOWS


def _usage(_root):
    return (1_000, 8_000)


def _mac_fixture(tmp_path):
    root = tmp_path / "Volumes"
    for name in ("Macintosh HD", "FLASH", "Installer", "NoUUID"):
        (root / name).mkdir(parents=True)
    infos = {
        "Macintosh HD": {"MountPoint": "/", "Internal": True, "VolumeUUID": "ROOT"},
        "FLASH": {
            "MountPoint": "/Volumes/FLASH",
            "Internal": False,
            "Ejectable": True,
            "RemovableMedia": True,
            "VolumeUUID": "1A2B-3C4D",
            "VolumeName": "FLASH",
            "BusProtocol": "USB",
        },
        "Installer": {
            "MountPoint": "/Volumes/Installer",
            "Internal": False,
            "Ejectable": True,
            "VolumeUUID": "DMG",
            "BusProtocol": "Disk Image",
        },
        "NoUUID": {"MountPoint": "/Volumes/NoUUID", "Internal": False, "Ejectable": True},
    }

    def runner(args):
        assert args[:3] == ["diskutil", "info", "-plist"]
        name = args[3].rsplit("/", 1)[-1]
        return plistlib.dumps(infos[name])

    return str(root), runner


def test_macos_lists_only_real_removable(tmp_path):
    root, runner = _mac_fixture(tmp_path)
    found = volumes.list_removable(system=MACOS, runner=runner, volumes_root=root, usage=_usage)
    assert [v.id for v in found] == ["1A2B-3C4D"]
    vol = found[0]
    assert (vol.label, vol.root, vol.free_bytes, vol.total_bytes) == (
        "FLASH",
        "/Volumes/FLASH",
        1_000,
        8_000,
    )


def test_macos_resolve(tmp_path):
    root, runner = _mac_fixture(tmp_path)
    kw = dict(system=MACOS, runner=runner, volumes_root=root, usage=_usage)
    assert volumes.resolve("1A2B-3C4D", **kw) == "/Volumes/FLASH"
    assert volumes.resolve("GONE", **kw) is None


def test_macos_runner_failure_skips_volume(tmp_path):
    root = tmp_path / "Volumes"
    (root / "X").mkdir(parents=True)

    def broken(_args):
        raise OSError("diskutil missing")

    assert volumes.list_removable(system=MACOS, runner=broken, volumes_root=str(root)) == []


class FakeWinApi:
    def drives(self):
        return ["C:\\", "E:\\", "F:\\", "G:\\"]

    def drive_type(self, root):
        return {"C:\\": 3, "E:\\": 2, "F:\\": 2, "G:\\": 5}[root]

    def volume_info(self, root):
        return {"E:\\": ("RAFBACKUP", 0x1234ABCD), "F:\\": None}.get(root)


def test_windows_removable_by_serial():
    found = volumes.list_removable(system=WINDOWS, api=FakeWinApi(), usage=_usage)
    assert [(v.id, v.label, v.root) for v in found] == [("1234ABCD", "RAFBACKUP", "E:\\")]
    assert volumes.resolve("1234ABCD", system=WINDOWS, api=FakeWinApi(), usage=_usage) == "E:\\"


def test_unsupported_system_returns_empty():
    assert volumes.list_removable(system=LINUX) == []
