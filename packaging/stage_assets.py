#!/usr/bin/env python3
"""Stage only Git-tracked Core resources so private library files cannot leak."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "build" / "package-assets" / "resources"
ROOT_FILES = {"app.html", "reader.html", "LICENSE", "THIRD_PARTY_NOTICES.md"}
RESOURCE_PREFIXES = ("data/", "demo/library/")


def tracked_resources():
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", *sorted(ROOT_FILES), "data", "demo/library"],
        cwd=ROOT, check=True, stdout=subprocess.PIPE)
    relative = [Path(item.decode("utf-8"))
                for item in result.stdout.split(b"\0") if item]
    return [path for path in relative
            if path.as_posix() in ROOT_FILES or path.as_posix().startswith(RESOURCE_PREFIXES)]


def validate_demo_manifest(paths):
    known = {path.as_posix() for path in paths}
    manifest_path = ROOT / "data" / "manifest.example.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    missing = []
    for book in manifest.get("books", []):
        for chapter in book.get("chapters", []):
            expected = "data/" + chapter["file"]
            if expected not in known:
                missing.append(expected)
        job = "demo/library/jobs/%s/job.json" % book["id"]
        if job not in known:
            missing.append(job)
    if missing:
        raise SystemExit("packaged demo manifest references untracked files: " + ", ".join(missing))


def stage(output):
    output = output.resolve()
    safe_parent = (ROOT / "build").resolve()
    if safe_parent not in output.parents:
        raise SystemExit("asset staging output must be inside the project build directory")
    paths = tracked_resources()
    validate_demo_manifest(paths)
    if output.exists():
        shutil.rmtree(output)
    for relative in paths:
        source = ROOT / relative
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    print("Staged %d tracked resources in %s" % (len(paths), output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    stage(args.output)


if __name__ == "__main__":
    main()
