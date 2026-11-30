#!/usr/bin/env python3
"""Prepare the project virtual environment used by VS Code's app launches."""

from pathlib import Path
import os
import shutil
import subprocess
import sys
import uuid


def environment_python(environment, windows=None):
    if windows is None:
        windows = os.name == "nt"
    return environment / ("Scripts/python.exe" if windows else "bin/python")


def usable_python(command, require_pip=False):
    """Probe the executable: a file can exist even when its base Python is gone."""
    code = "import sys; assert sys.version_info >= (3, 11)"
    if require_pip:
        code += "; import pip"
    try:
        result = subprocess.run(
            [*command, "-c", code], capture_output=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def find_python():
    candidates = [[getattr(sys, "_base_executable", sys.executable)]]
    if os.name == "nt":
        candidates.append(["py", "-3"])
    for name in ["python3"] + ["python3.%s" % minor for minor in range(15, 10, -1)] + ["python"]:
        executable = shutil.which(name)
        if executable:
            candidates.append([executable])
        if sys.platform == "darwin":
            # GUI-launched VS Code may not inherit Homebrew's PATH.
            candidates.extend([[str(Path(prefix) / name)] for prefix in (
                "/opt/homebrew/bin", "/usr/local/bin",
            )])
    for command in candidates:
        if usable_python(command):
            return command
    raise RuntimeError(
        "Python 3.11 or newer is required. Install it and restart VS Code, "
        "then run the Install Python dependencies task again."
    )


def prepare_environment(root):
    environment = root / ".venv"
    python = environment_python(environment)
    if usable_python([str(python)], require_pip=True):
        return python
    # Find a replacement before moving an existing environment out of the way.
    command = find_python()
    if environment.exists():
        backup = root / (".venv.broken-" + uuid.uuid4().hex)
        environment.rename(backup)
        print("Preserved unusable environment at %s" % backup, flush=True)
    subprocess.run([*command, "-m", "venv", str(environment)], check=True)
    return python


def main():
    root = Path(__file__).resolve().parents[1]
    python = prepare_environment(root)
    subprocess.run([
        str(python), "-m", "pip", "install", "-r", str(root / "requirements.txt"),
    ], check=True)


if __name__ == "__main__":
    main()
