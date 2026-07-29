#!/usr/bin/env python3
"""Create/update .venv with a hardware-appropriate PyTorch wheel."""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import venv
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
TORCH_VERSION = "2.13.0"


def has_nvidia_gpu():
    executable = shutil.which("nvidia-smi")
    if not executable:
        return False
    result = subprocess.run(
        [executable, "-L"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=False)
    return result.returncode == 0


def venv_python(venv_dir):
    name = "python.exe" if os.name == "nt" else "python"
    return venv_dir / ("Scripts" if os.name == "nt" else "bin") / name


def run(command):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run([str(x) for x in command], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", type=Path, default=PROJECT / ".venv")
    parser.add_argument("--cpu", action="store_true", help="force the CPU wheel")
    args = parser.parse_args()

    venv_dir = args.venv.resolve()
    if not venv_python(venv_dir).exists():
        print("Creating", venv_dir)
        # POSIX framework/embedded Python executables may use an rpath relative
        # to their original installation. Copying that launcher into a venv can
        # make libpython unresolvable; the standard CLI uses symlinks here too.
        venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(venv_dir)
    python = venv_python(venv_dir)

    use_cuda = not args.cpu and has_nvidia_gpu()
    if use_cuda:
        torch_index = "https://download.pytorch.org/whl/cu130"
        backend = "CUDA 13.0"
    elif platform.system() == "Darwin":
        torch_index = None  # PyPI's macOS wheel supports MPS where available.
        backend = "MPS/CPU"
    else:
        torch_index = "https://download.pytorch.org/whl/cpu"
        backend = "CPU"

    print("Selected PyTorch backend:", backend)
    torch_command = [python, "-m", "pip", "install", "--upgrade",
                     "torch==" + TORCH_VERSION]
    if torch_index:
        torch_command += ["--index-url", torch_index]
    run(torch_command)
    run([python, "-m", "pip", "install", "--upgrade", "-r",
         PROJECT / "requirements.txt"])
    run([python, "-c",
         "import torch; print('torch', torch.__version__, 'device', "
         "'cuda' if torch.cuda.is_available() else "
         "('mps' if torch.backends.mps.is_available() else 'cpu'))"])


if __name__ == "__main__":
    main()
