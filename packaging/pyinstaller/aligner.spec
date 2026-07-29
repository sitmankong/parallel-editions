# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files


ROOT = Path(SPECPATH).parents[1]
engine_data = [
    (str(ROOT / "tools" / "pipeline" / "structure-review.html"), "engine"),
    (str(ROOT / "tools" / "vendor" / "bertalign" / "bertalign" / "corelib.py"),
     "engine/vendor/bertalign"),
    (str(ROOT / "LICENSE"), "licenses"),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "licenses"),
    (str(ROOT / "tools" / "vendor" / "bertalign" / "LICENCE"),
     "licenses/Bertalign"),
]
engine_data += collect_data_files("sentence_transformers")
engine_data += collect_data_files("transformers")

version_file = ROOT / "packaging" / "windows" / "aligner_version_info.txt"
binary_name = "ParallelEditionsAligner" if sys.platform == "win32" else "parallel-editions-aligner"
a = Analysis(
    [str(ROOT / "packaging" / "entrypoints" / "aligner.py")],
    pathex=[str(ROOT / "tools"), str(ROOT / "tools" / "pipeline")],
    binaries=[],
    datas=engine_data,
    hiddenimports=[
        "alignment_engine", "run", "bertaligner", "emit", "evalgold", "ingest",
        "pairing", "quality", "refine", "segment", "structure_review",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=binary_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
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
    name="ParallelEditionsAligner",
)
