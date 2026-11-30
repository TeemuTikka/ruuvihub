"""Check F5 setup recovery and interpreter discovery across host platforms."""

from pathlib import Path, PurePosixPath
import subprocess
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import setup_dev


@pytest.mark.parametrize("windows, relative", [
    (False, "bin/python"), (True, "Scripts/python.exe"),
])
def test_environment_executable_paths(tmp_path, windows, relative):
    assert setup_dev.environment_python(tmp_path, windows) == tmp_path / relative


@pytest.mark.parametrize("failure", [
    FileNotFoundError(),
    subprocess.TimeoutExpired("python", 15),
    subprocess.CompletedProcess([], -6),
])
def test_unusable_interpreter_is_rejected(monkeypatch, failure):
    def run(*args, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(setup_dev.subprocess, "run", run)
    assert not setup_dev.usable_python(["missing-python"])


def test_real_probe_detects_missing_pip(tmp_path):
    # The actual probe checks version and pip rather than just file existence.
    assert setup_dev.usable_python([sys.executable], require_pip=True)
    shadow = tmp_path / "pip.py"
    shadow.write_text("raise ImportError('pip is broken')")
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); "
         "import setup_dev; assert not setup_dev.usable_python([sys.executable], True)",
         str(Path(setup_dev.__file__).parent)],
        cwd=tmp_path, capture_output=True,
    )
    assert result.returncode == 0, result.stderr.decode()


@pytest.mark.parametrize("platform, expected", [
    ("darwin", ["/opt/homebrew/bin/python3.14"]),
    ("win32", ["py", "-3"]),
])
def test_discovers_python_without_path(monkeypatch, platform, expected):
    monkeypatch.setattr(setup_dev, "os", SimpleNamespace(name="nt" if platform == "win32" else "posix"))
    monkeypatch.setattr(setup_dev.sys, "platform", platform)
    if platform == "darwin":
        # Use the simulated platform's path rules even on a Windows runner.
        monkeypatch.setattr(setup_dev, "Path", PurePosixPath)
    monkeypatch.setattr(setup_dev.shutil, "which", lambda name: None)
    monkeypatch.setattr(setup_dev, "usable_python", lambda command: command == expected)
    assert setup_dev.find_python() == expected


def test_missing_replacement_preserves_existing_environment(tmp_path, monkeypatch):
    environment = tmp_path / ".venv"
    environment.mkdir()
    marker = environment / "preserve.txt"
    marker.write_text("existing environment")
    monkeypatch.setattr(setup_dev, "usable_python", lambda *args, **kwargs: False)

    def unavailable():
        raise RuntimeError("Python 3.11 or newer is required")

    monkeypatch.setattr(setup_dev, "find_python", unavailable)
    with pytest.raises(RuntimeError, match="3.11"):
        setup_dev.prepare_environment(tmp_path)
    assert marker.read_text() == "existing environment"


def test_broken_environment_is_backed_up_and_rebuilt(tmp_path):
    environment = tmp_path / ".venv"
    python = setup_dev.environment_python(environment)
    python.parent.mkdir(parents=True)
    python.write_text("unusable Python executable")
    repaired = setup_dev.prepare_environment(tmp_path)
    assert setup_dev.usable_python([str(repaired)], require_pip=True)
    backups = list(tmp_path.glob(".venv.broken-*"))
    assert len(backups) == 1
    assert setup_dev.environment_python(backups[0]).read_text() == "unusable Python executable"


def test_healthy_environment_is_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_dev, "usable_python", lambda *args, **kwargs: True)

    def unexpected():
        pytest.fail("A healthy environment should not need another Python")

    monkeypatch.setattr(setup_dev, "find_python", unexpected)
    assert setup_dev.prepare_environment(tmp_path) == setup_dev.environment_python(tmp_path / ".venv")
