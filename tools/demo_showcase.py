#!/usr/bin/env python3
"""Create a resettable library with one book at each demo stage.

The tracked demo artifacts remain complete and unchanged. This command copies
only the material needed for the live presentation into work/demo-showcase.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
PIPELINE = PROJECT / "tools" / "pipeline"
DEMO_JOBS = PROJECT / "demo" / "library" / "jobs"
DEMO_DATA = PROJECT / "data"
DEFAULT_ROOT = PROJECT / "work" / "demo-showcase"
MARKER = ".parallel-editions-demo-showcase"

sys.path.insert(0, str(PIPELINE))
import pairing  # noqa: E402


STAGED_BOOKS = {
    "tao-te-ching": {
        "status": "awaiting_structure_review",
        "percent": 100,
        "stage": "Structure ready for review",
    },
    "mdn-how-web-works": {
        "status": "structure_confirmed",
        "percent": 100,
        "stage": "Structure confirmed — ready to generate alignment",
    },
    "aesop-1840": {
        "status": "ready",
        "percent": 100,
        "stage": "Reader is ready",
    },
}
IMPORT_BOOK = "analects"
READER_BOOK = "aesop-1840"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _safe_destination(root: Path) -> Path:
    root = root.expanduser().resolve()
    forbidden = {PROJECT.resolve(), PROJECT.parent.resolve(), Path.home().resolve()}
    if root in forbidden or root.parent == root:
        raise ValueError("refusing to replace a broad or project-level directory")
    if root.exists() and any(root.iterdir()) and not (root / MARKER).is_file():
        raise ValueError(
            "refusing to replace an existing directory that is not a demo showcase: %s"
            % root
        )
    return root


def _job_paths(job_root: Path, book_id: str) -> dict[str, str]:
    uploads = job_root / book_id / "uploads"
    return {
        "source": str((uploads / "original.epub").resolve()),
        "translation": str((uploads / "translation.epub").resolve()),
    }


def _draft_tao_profile(job_dir: Path) -> None:
    pipeline_job = job_dir / "pipeline" / "tao-te-ching"
    structures = {
        side: read_json(pipeline_job / side / "structure.json")
        for side in ("en", "zh")
    }
    draft = pairing.build_profile(
        structures["en"],
        structures["zh"],
        review={
            "status": "draft",
            "anchors": [],
            "included": {"en": [], "zh": []},
            "excluded": {"en": [], "zh": []},
            "no_counterpart": {"en": [], "zh": []},
            "notes": "Showcase starting point: review the inferred pairs and add hard mappings.",
        },
    )
    write_json(pipeline_job / "structure-profile.json", draft)
    (pipeline_job / "report.json").unlink(missing_ok=True)


def _remove_alignment_report(job_dir: Path, book_id: str) -> None:
    (job_dir / "pipeline" / book_id / "report.json").unlink(missing_ok=True)


def _stage_jobs(root: Path, final_root: Path) -> None:
    jobs_root = root / "jobs"
    for book_id, demo_state in STAGED_BOOKS.items():
        source = DEMO_JOBS / book_id
        if not source.is_dir():
            raise FileNotFoundError("missing packaged demo job: %s" % source)
        destination = jobs_root / book_id
        shutil.copytree(source, destination)

        if book_id == "tao-te-ching":
            _draft_tao_profile(destination)
        elif book_id == "mdn-how-web-works":
            _remove_alignment_report(destination, book_id)

        state = read_json(destination / "job.json")
        state.update(
            status=demo_state["status"],
            progress={"percent": demo_state["percent"], "stage": demo_state["stage"]},
            paths=_job_paths(final_root / "jobs", book_id),
            log=["Reset by tools/demo_showcase.py for the staged product demo."],
        )
        if book_id != "aesop-1840":
            state.pop("report_summary", None)
        write_json(destination / "job.json", state)


def _stage_reader_data(root: Path) -> None:
    manifest = read_json(DEMO_DATA / "manifest.example.json")
    reader_entry = next(
        book for book in manifest.get("books", []) if book.get("id") == READER_BOOK
    )
    data_root = root / "data"
    shutil.copytree(DEMO_DATA / READER_BOOK, data_root / READER_BOOK)
    write_json(data_root / "manifest.json", {"books": [reader_entry]})


def _stage_import_samples(root: Path) -> None:
    source = DEMO_JOBS / IMPORT_BOOK / "uploads"
    samples = root / "import-samples"
    samples.mkdir(parents=True, exist_ok=True)
    for side, name in (
        ("original.epub", "analects-original-en.epub"),
        ("translation.epub", "analects-translation-zh.epub"),
    ):
        destination = samples / name
        shutil.copy2(source / side, destination)
        if not zipfile.is_zipfile(destination):
            raise RuntimeError("invalid staged EPUB: %s" % destination)
    (samples / "README.txt").write_text(
        "Import demo\n"
        "===========\n\n"
        "Title: The Analects · 論語\n"
        "Original (English): analects-original-en.epub\n"
        "Translation (Chinese): analects-translation-zh.epub\n",
        encoding="utf-8",
    )


def _build_showcase(root: Path, final_root: Path) -> None:
    root.mkdir(parents=True)
    (root / MARKER).write_text("resettable staged demo library\n", encoding="utf-8")
    _stage_jobs(root, final_root)
    _stage_reader_data(root)
    _stage_import_samples(root)


def reset_showcase(destination: Path | str = DEFAULT_ROOT) -> Path:
    """Safely replace a marked showcase directory and return its path."""
    root = _safe_destination(Path(destination))
    root.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=root.name + "-", dir=root.parent))
    try:
        temporary.rmdir()
        _build_showcase(temporary, root)
        if root.exists():
            shutil.rmtree(root)
        shutil.move(str(temporary), str(root))
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return root


def launch_showcase(root: Path, extra_args: list[str]) -> int:
    command = [
        sys.executable,
        str(PROJECT / "tools" / "app.py"),
        "--library-root",
        str(root),
        *extra_args,
    ]
    return subprocess.call(command, cwd=PROJECT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--library-root",
        type=Path,
        default=DEFAULT_ROOT,
        help="resettable showcase directory (default: work/demo-showcase)",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        help="start the app with the staged library after resetting it",
    )
    args, app_args = parser.parse_known_args()
    if app_args and not args.launch:
        parser.error("app options require --launch")
    root = reset_showcase(args.library_root)
    print("Demo showcase reset: %s" % root)
    print("Import samples: %s" % (root / "import-samples"))
    if args.launch:
        return launch_showcase(root, app_args)
    print(
        "Start it with: %s tools/app.py --library-root \"%s\""
        % (sys.executable, root)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
