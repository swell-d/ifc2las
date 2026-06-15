# -*- mode: python ; coding: utf-8 -*-
# Build the onefile exe:
#   .\.venv\Scripts\pyinstaller.exe --clean --noconfirm ifc2las.spec
# Result: dist\ifc2las.exe
#
# collect_all pulls in native modules and data (proj.db for pyproj, the
# OpenCASCADE engine for ifcopenshell, the lazrs backend for laspy, the
# libe57 extension for pye57).

from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []
for pkg in ("ifcopenshell", "laspy", "lazrs", "pyproj", "pye57"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["ifc2las.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PySide2", "IPython"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ifc2las",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    runtime_tmpdir=None,
)
