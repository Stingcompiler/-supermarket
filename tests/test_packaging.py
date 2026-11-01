"""الوحدة 1.12: حراسات ثابتة على ملفات البناء (البناء الفعلي: `uv run python build.py --smoke`)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_spec_bundles_runtime_resources():
    spec = (ROOT / "raf.spec").read_text(encoding="utf-8")
    for needed in ('"VERSION"', '"frontend" / "dist"', '"fonts"', "console=False", "Raf.app"):
        assert needed in spec, needed
    assert "onefile" not in spec.lower()


def test_installer_keeps_data_and_ships_webview2():
    iss = (ROOT / "installer" / "raf.iss").read_text(encoding="utf-8")
    assert "{commonappdata}\\RafStore" in iss
    assert "uninsneveruninstall" in iss
    assert "MicrosoftEdgeWebView2RuntimeInstallerX64.exe" in iss
    assert "/silent /install" in iss
    assert "MB_DEFBUTTON2" in iss  # حذف البيانات خيار صريح، والافتراضي «لا»
    assert "PrivilegesRequired=lowest" in iss


def test_build_script_uses_platform_layer_for_os():
    text = (ROOT / "build.py").read_text(encoding="utf-8")
    assert "from backend.platform._os import" in text
    assert "--smoke" in text


def test_installer_script_is_utf8_with_bom_and_shipped_languages_only():
    raw = (ROOT / "installer" / "raf.iss").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "النصوص العربية في .iss تحتاج UTF-8 مع BOM"
    text = raw.decode("utf-8-sig")
    assert "Arabic.isl" not in text  # غير مشحونة مع Inno Setup 6
    assert "compiler:Default.isl" in text
