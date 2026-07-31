# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import sys


ROOT = Path(SPECPATH).parents[1]
STAGED_RESOURCES = ROOT / "build" / "package-assets" / "resources"
if not STAGED_RESOURCES.is_dir():
    raise SystemExit("run `python packaging/stage_assets.py` before PyInstaller")

version_file = ROOT / "packaging" / "windows" / "version_info.txt"
a = Analysis(
    [str(ROOT / "packaging" / "entrypoints" / "core.py")],
    pathex=[str(ROOT / "tools"), str(ROOT / "tools" / "pipeline")],
    binaries=[],
    datas=[(str(STAGED_RESOURCES), "resources")],
    hiddenimports=["app", "alignment_backend", "cloud_library", "emit", "ingest", "pairing"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch", "sentence_transformers", "transformers", "tokenizers",
        "numpy", "numba", "pysbd", "faiss", "tkinter",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Parallel Editions",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(version_file) if sys.platform == "win32" else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Parallel Editions",
)
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Parallel Editions.app",
        icon=None,
        bundle_identifier="com.parallel-editions.desktop",
        version="0.1.0",
        info_plist={
            "CFBundleDisplayName": "Parallel Editions",
            "CFBundleShortVersionString": "0.1.0",
            "CFBundleVersion": "1",
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
        },
    )
