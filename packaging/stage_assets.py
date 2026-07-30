#!/usr/bin/env python3
"""Stage only Git-tracked Core resources so private library files cannot leak."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import urllib.parse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "build" / "package-assets" / "resources"
ROOT_FILES = {"app.html", "reader.html", "LICENSE", "THIRD_PARTY_NOTICES.md"}
RESOURCE_PREFIXES = ("data/", "demo/library/")
CLOUD_ENV = {
    "PARALLEL_EDITIONS_SUPABASE_URL": "url",
    "PARALLEL_EDITIONS_SUPABASE_KEY": "publishable_key",
    "PARALLEL_EDITIONS_CLOUD_BUCKET": "bucket",
}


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


def cloud_build_config(environ=None, local_path=None):
    """Return public desktop client configuration without copying dotenv files."""
    values = dict(environ or os.environ)
    local_path = Path(local_path or ROOT / ".env.local")
    if local_path.is_file():
        for raw in local_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = (item.strip() for item in line.split("=", 1))
            if key not in CLOUD_ENV or values.get(key):
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key] = value
    url = values.get("PARALLEL_EDITIONS_SUPABASE_URL", "").rstrip("/")
    key = values.get("PARALLEL_EDITIONS_SUPABASE_KEY", "")
    if not url and not key:
        return None
    if not url or not key:
        raise SystemExit("both Supabase URL and publishable key are required for a cloud build")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise SystemExit("packaged Supabase URL must be HTTPS")
    if any(char.isspace() for char in key):
        raise SystemExit("packaged Supabase publishable key is invalid")
    return {
        "url": url,
        "publishable_key": key,
        "bucket": values.get("PARALLEL_EDITIONS_CLOUD_BUCKET") or "parallel-editions",
    }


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
    cloud_config = cloud_build_config()
    if cloud_config:
        (output / "cloud-config.json").write_text(
            json.dumps(cloud_config, indent=2) + "\n", encoding="utf-8")
    print("Staged %d tracked resources in %s" % (len(paths), output))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    stage(args.output)


if __name__ == "__main__":
    main()
