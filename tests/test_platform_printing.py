"""الوحدة 1.7: platform/printing على بديل file وبمحاكاة lp/lpstat."""

import subprocess

import pytest

from backend.platform import printing
from backend.platform._os import LINUX, MACOS


def test_file_backend_writes_exact_bytes(tmp_path):
    data = b"\x1b@hello\x1dV\x42\x00"
    out = printing.send_raw(f"file:{tmp_path}", data)
    assert open(out, "rb").read() == data


def test_file_printer_listed_only_when_configured(tmp_path, monkeypatch):
    monkeypatch.delenv("RAF_PRINT_FILE_DIR", raising=False)
    assert printing.list_printers(system=LINUX) == []
    monkeypatch.setenv("RAF_PRINT_FILE_DIR", str(tmp_path))
    got = printing.list_printers(system=LINUX)
    assert [(p.id, p.kind) for p in got] == [(f"file:{tmp_path}", "file")]


def test_empty_data_rejected(tmp_path):
    with pytest.raises(printing.PrintError):
        printing.send_raw(f"file:{tmp_path}", b"")


def _proc(args, rc=0, stdout=b"", stderr=b""):
    return subprocess.CompletedProcess(args, rc, stdout, stderr)


def test_macos_list_parses_lpstat(monkeypatch):
    monkeypatch.delenv("RAF_PRINT_FILE_DIR", raising=False)

    def runner(args, **kw):
        assert args == ["lpstat", "-e"]
        return _proc(args, stdout="XP_58\nEPSON_TM_T20\n")

    got = printing.list_printers(system=MACOS, runner=runner)
    assert [p.id for p in got] == ["XP_58", "EPSON_TM_T20"]


def test_macos_list_empty_when_cups_has_no_queue(monkeypatch):
    monkeypatch.delenv("RAF_PRINT_FILE_DIR", raising=False)
    assert printing.list_printers(system=MACOS, runner=lambda a, **k: _proc(a, rc=1)) == []


def test_macos_send_uses_raw_queue():
    seen = {}

    def runner(args, **kw):
        seen["args"], seen["input"] = args, kw["input"]
        return _proc(args, stdout=b"request id is XP_58-7 (1 file(s))")

    out = printing.send_raw("XP_58", b"\x1b@", system=MACOS, runner=runner)
    assert seen == {"args": ["lp", "-d", "XP_58", "-o", "raw"], "input": b"\x1b@"}
    assert "XP_58-7" in out


def test_macos_send_failure_surfaces_cups_error():
    def runner(args, **kw):
        return _proc(args, rc=1, stderr=b"lp: The printer or class does not exist.")

    with pytest.raises(printing.PrintError, match="does not exist"):
        printing.send_raw("NOPE", b"\x1b@", system=MACOS, runner=runner)


def test_unsupported_system_raises():
    with pytest.raises(printing.PrintError):
        printing.send_raw("x", b"\x1b@", system=LINUX)
