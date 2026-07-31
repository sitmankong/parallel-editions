# -*- coding: utf-8 -*-
"""Standalone entry point for the optional Parallel Editions Alignment Engine."""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from pathlib import Path


APP_VERSION = "0.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = bool(getattr(sys, "frozen", False))
PIPELINE_DIR = os.path.join(HERE, "pipeline")
if FROZEN:
    PIPELINE_DIR = os.path.join(getattr(sys, "_MEIPASS", HERE), "engine")
sys.path.insert(0, PIPELINE_DIR)


def configure_model_cache():
    """Keep downloaded model weights outside the executable and app bundle."""
    if not FROZEN or os.environ.get("HF_HOME"):
        return
    home = os.path.abspath(os.path.expanduser("~"))
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or home
        app_data = os.path.join(base, "Parallel Editions")
    elif system == "Darwin":
        app_data = os.path.join(home, "Library", "Application Support", "Parallel Editions")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
        app_data = os.path.join(base, "parallel-editions")
    os.environ["HF_HOME"] = os.path.join(app_data, "models", "huggingface")


configure_model_cache()


def model_cache_ready(cache_root=None):
    """Return whether the LaBSE Sentence Transformers snapshot is complete."""
    cache_root = cache_root or os.environ.get(
        "HF_HOME", os.path.join(os.path.expanduser("~"), ".cache", "huggingface"))
    snapshots = (Path(cache_root) / "hub" /
                 "models--sentence-transformers--LaBSE" / "snapshots")
    required = (
        "modules.json", "config.json", "model.safetensors", "vocab.txt",
        "1_Pooling/config.json", "2_Dense/config.json", "2_Dense/model.safetensors",
    )
    try:
        return any(all((snapshot / relative).is_file() for relative in required)
                   for snapshot in snapshots.iterdir() if snapshot.is_dir())
    except OSError:
        return False


def configure_offline_model_cache():
    """Avoid Hub requests once the pinned LaBSE snapshot is fully cached."""
    if model_cache_ready():
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        return True
    return False


def configure_console_io():
    """Use one UTF-8 sidecar protocol on Windows, macOS, and Linux."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="backslashreplace")


def capabilities():
    import torch

    if torch.cuda.is_available():
        backend = "cuda"
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        backend = "mps"
    else:
        backend = "cpu"
    model_cache = os.environ.get(
        "HF_HOME", os.path.join(os.path.expanduser("~"), ".cache", "huggingface"))
    return {
        "schema_version": 1,
        "engine_version": APP_VERSION,
        "platform": platform.system().lower(),
        "machine": platform.machine().lower(),
        "backend": backend,
        "model": "sentence-transformers/LaBSE",
        "model_bundled": False,
        "model_cached": model_cache_ready(model_cache),
        "model_cache": model_cache,
        "refinement_optional": True,
    }


def main(argv=None):
    configure_console_io()
    configure_offline_model_cache()
    argv = list(sys.argv[1:] if argv is None else argv)
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("--capabilities", action="store_true")
    probe.add_argument("--version", action="store_true")
    known, _ = probe.parse_known_args(argv)
    if known.capabilities:
        print(json.dumps(capabilities(), ensure_ascii=False))
        return 0
    if known.version:
        print("Parallel Editions Alignment Engine " + APP_VERSION)
        return 0

    import run
    original = sys.argv
    try:
        sys.argv = [original[0]] + argv
        return run.main() or 0
    finally:
        sys.argv = original


if __name__ == "__main__":
    raise SystemExit(main())
