#!/usr/bin/env python3
"""Create the local environment and start the application."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv


ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
DEPENDENCY_MARKER = VENV_DIR / ".requirements.sha256"
APP = ROOT / "app.py"


def python_executable() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def requirements_digest() -> str:
    return hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()


def environment_is_ready(python: Path) -> bool:
    if not python.exists():
        return False
    marker = DEPENDENCY_MARKER.read_text(encoding="utf-8").strip() if DEPENDENCY_MARKER.exists() else ""
    if marker != requirements_digest():
        return False
    result = subprocess.run(
        [
            str(python),
            "-c",
            "import flask, qrcode, PIL",
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def main() -> None:
    python = python_executable()
    if not environment_is_ready(python):
        if not python.exists():
            print("Creating the virtual environment...")
            venv.EnvBuilder(with_pip=True).create(VENV_DIR)
        print("Installing application dependencies...")
        subprocess.run(
            [str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)],
            check=True,
        )
        DEPENDENCY_MARKER.write_text(requirements_digest(), encoding="utf-8")

    os.execv(str(python), [str(python), str(APP), *sys.argv[1:]])


if __name__ == "__main__":
    main()
