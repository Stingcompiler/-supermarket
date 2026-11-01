"""الوحدة 1.3: platform/paths — الحساب لكل نظام بحقن اسم النظام."""

from pathlib import Path, PureWindowsPath

import pytest

from backend.platform import paths
from backend.platform._os import LINUX, MACOS, WINDOWS


def test_windows_uses_programdata():
    got = paths.base_data_dir(WINDOWS, {"PROGRAMDATA": r"D:\ProgramData"}, r"C:\Users\x")
    assert got == PureWindowsPath(r"D:\ProgramData\RafStore")


def test_windows_default_when_env_missing():
    got = paths.base_data_dir(WINDOWS, {}, r"C:\Users\x")
    assert got == PureWindowsPath(r"C:\ProgramData\RafStore")


def test_macos_application_support():
    got = paths.base_data_dir(MACOS, {}, "/Users/owner")
    assert str(got) == "/Users/owner/Library/Application Support/RafStore"


def test_override_wins_on_every_system(tmp_path):
    for system in (WINDOWS, MACOS, LINUX):
        assert str(paths.base_data_dir(system, {"RAF_DATA_DIR": str(tmp_path)}, "/h")) == str(
            tmp_path
        )


def test_unknown_system_rejected():
    with pytest.raises(ValueError):
        paths.base_data_dir("plan9", {}, "/h")


def test_dirs_created_under_override(tmp_path, monkeypatch):
    target = tmp_path / "data"
    monkeypatch.setenv("RAF_DATA_DIR", str(target))
    assert paths.data_dir() == target and target.is_dir()
    for fn, name in (
        (paths.logs_dir, "logs"),
        (paths.media_dir, "media"),
        (paths.backups_dir, "backups"),
    ):
        assert fn() == target / name and (target / name).is_dir()
    assert paths.db_path() == target / "store.db"


def test_reader_dir_sanitises_id(tmp_path, monkeypatch):
    monkeypatch.setenv("RAF_DATA_DIR", str(tmp_path))
    got = paths.reader_dir("../../etc/abc-123")
    assert got == tmp_path / "reader" / "etcabc-123"
    assert got.resolve().is_relative_to(tmp_path.resolve())
    with pytest.raises(ValueError):
        paths.reader_dir("../..")


def test_resource_dir_is_repo_root_in_development():
    assert (paths.resource_dir() / "VERSION").is_file()
    assert paths.resource_dir() == Path(__file__).resolve().parent.parent
