# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec واحد للنظامين (onedir). يُشغَّل عبر build.py لا مباشرة.
# المتغيرات RAF_SYSTEM و RAF_VERSION يضبطها build.py.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
SYSTEM = os.environ["RAF_SYSTEM"]
VERSION = os.environ["RAF_VERSION"]

datas = [
    (str(ROOT / "VERSION"), "."),
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(ROOT / "backend" / "printing" / "fonts"), "backend/printing/fonts"),
    (str(ROOT / "backend" / "backup" / "bip39-english.txt"), "backend/backup"),
    (str(ROOT / "backend" / "alerts" / "sounds"), "backend/alerts/sounds"),
    (str(ROOT / "backend" / "licensing" / "public_key.txt"), "backend/licensing"),
    (str(ROOT / "backend" / "core" / "locale"), "backend/core/locale"),
]
datas += collect_data_files("django", includes=["**/locale/ar/**", "**/locale/en/**"])
datas += collect_data_files("rest_framework", includes=["**/locale/ar/**", "**/locale/en/**"])
datas += collect_data_files("escpos")
# ملفات الترحيل تُضمَّن كوحدات عبر collect_submodules أدناه.

hiddenimports = (
    collect_submodules("backend")
    + collect_submodules("rest_framework")
    + collect_submodules("django.contrib.auth")
    + collect_submodules("django.contrib.contenttypes")
    + collect_submodules("django.contrib.sessions")
    + collect_submodules("waitress")
    + ["django.db.backends.sqlite3.base"]
)

a = Analysis(
    [str(ROOT / "launcher" / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "django.contrib.admin"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Raf",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name="Raf", upx=False)

if SYSTEM == "macos":
    app = BUNDLE(
        coll,
        name="Raf.app",
        bundle_identifier="com.stingsystems.raf",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": "رفّ لإدارة المتاجر",
            "CFBundleName": "Raf",
            "CFBundleShortVersionString": VERSION,
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
        },
    )
