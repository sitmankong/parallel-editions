# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files, copy_metadata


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
engine_data += copy_metadata("hf_xet")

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
    # Bertalign's Numba kernels are not parallel=True. The TBB pool is unused,
    # and Numba's Windows wheel does not ship the tbb12.dll it would require.
    excludes=["tkinter", "numba.np.ufunc.tbbpool"],
    noarchive=False,
)

# Torch wheels carry deeply nested third-party license/source trees in their
# dist-info metadata. They are not used at runtime, duplicate the project's
# consolidated notices, and can make Inno Setup exceed legacy Windows path
# limits. Retain Torch's top-level metadata/licenses but omit that nested tree.
def keep_runtime_data(entry):
    destination = entry[0].replace("\\", "/")
    return not (
        destination.startswith("torch-")
        and "/licenses/third_party/" in destination
    )


a.datas = [entry for entry in a.datas if keep_runtime_data(entry)]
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
