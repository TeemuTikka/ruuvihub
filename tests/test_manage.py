"""Exercise the shared menu without touching a user's installation or network."""

from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import manage


def run_menu(answers, *, latest="v2.1.1", previous="v2.0.9"):
    responses = iter(answers)
    output = []
    def latest_version():
        if isinstance(latest, Exception):
            raise latest
        return latest
    backend = SimpleNamespace(versions=lambda: ("v2.1.0", previous), latest=latest_version)
    def read(prompt):
        value = next(responses)
        if isinstance(value, BaseException):
            raise value
        return value
    result = manage.menu(backend, read=read, write=output.append)
    return result, "\n".join(output)


def test_startup_checks_update_without_separate_command():
    result, output = run_menu(["0"])
    assert result == 0
    assert "Installed: v2.1.0" in output and "v2.1.1 - update available" in output
    assert "Check installed" not in output


@pytest.mark.parametrize("version", ["v2.1.0", "v2.0.8"])
def test_current_or_older_latest_cannot_trigger_update(version):
    result, output = run_menu(["1", "0"], latest=version)
    assert result == 0
    assert "Up to date." in output and "No newer verified release" in output


@pytest.mark.parametrize("choice, result", [("1", manage.UPDATE), ("2", manage.REVERT)])
def test_update_and_revert_need_confirmation(choice, result):
    assert run_menu([choice, "n", "0"])[0] == 0
    assert run_menu([choice, "y"])[0] == result


def test_missing_previous_cannot_trigger_revert():
    result, output = run_menu(["2", "0"], previous=None)
    assert result == 0 and "no previous release" in output


def test_install_latest_after_revert_reuses_the_retained_release():
    result, output = run_menu(["1", "y"], previous="v2.1.1")
    assert result == manage.REVERT and "already retained locally" in output
    assert run_menu(["1", "n", "0"], previous="v2.1.1")[0] == 0


@pytest.mark.parametrize("error", [OSError("offline"), ValueError("invalid release metadata signature")])
def test_failed_update_check_preserves_offline_revert_and_uninstall(error):
    result, output = run_menu(["2", "y"], latest=error)
    assert result == manage.REVERT and "Update check unavailable" in output
    assert "Up to date." not in output
    assert run_menu(["3", ""], latest=error)[0] == manage.KEEP_DATA
    assert run_menu(["1", "y"], latest=error)[0] == manage.UPDATE


def test_uninstall_default_and_explicit_purge():
    kept, message = run_menu(["3", ""])
    assert kept == manage.KEEP_DATA
    assert "database, settings, logs, certificates and backups" in message
    assert "Network-share archives and other uploaded files are always kept" in message
    assert run_menu(["3", "1"])[0] == manage.KEEP_DATA
    result, output = run_menu(["3", "2", manage.PURGE_CONFIRMATION])
    assert result == manage.PURGE_DATA
    assert "backups" in output and "mounts and junctions are preserved" in output


@pytest.mark.parametrize("answers", [
    ["3", "0", "0"], ["3", "2", "yes", "0"],
    ["3", "2", "", "0"], ["3", KeyboardInterrupt(), "0"],
    ["3", "2", KeyboardInterrupt(), "0"], [EOFError()],
])
def test_cancel_and_interrupted_prompts_do_not_remove_anything(answers):
    assert run_menu(answers)[0] == 0


def test_invalid_input_reprompts():
    assert run_menu(["bad", "3", "bad", "0", "0"])[0] == 0


def test_unrecognized_installation_fails_before_network_or_menu():
    def invalid():
        raise ValueError("custom service")
    backend = SimpleNamespace(versions=invalid, latest=lambda: pytest.fail("network"))
    with pytest.raises(ValueError, match="custom service"):
        manage.menu(backend, read=lambda prompt: pytest.fail("prompt"))


def test_windows_action_delegates_to_existing_backend(tmp_path, monkeypatch):
    import windows_update
    calls = []
    monkeypatch.setattr(windows_update, "manage", lambda *args: calls.append(args))
    manage.Backend("windows", tmp_path, tmp_path / "data").execute("revert")
    assert calls == [(tmp_path, tmp_path / "data", "revert")]


def test_pi_action_elevates_only_backend(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: calls.append((command, kw)))
    manage.Backend("pi", tmp_path, None).execute("update")
    assert calls == [([
        "sudo", "/usr/bin/python3", "-Es", str(tmp_path / "tools/pi_update.py"),
        "--base-dir", str(tmp_path), "update",
    ], {"check": True})]
