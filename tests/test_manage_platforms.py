"""Validate launcher process handoff using disposable backends, never live services."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def test_windows_installer_bundles_management_outside_selected_releases(tmp_path, monkeypatch):
    import build_windows_installer

    payload = tmp_path / "payload"
    (payload / "src").mkdir(parents=True)
    (payload / "VERSION").write_text("v2.1.1")
    inspected = []
    def compiler(command, **kwargs):
        staged = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("/DPayloadDirectory=")))
        management = staged / "management"
        assert (management / "release-public.hex").read_text().strip() == "01" * 32
        assert {"manage.py", "windows_manage.ps1", "windows_update.py", "windows_task.py", "windows_setup.py"} <= {
            path.name for path in management.iterdir()
        }
        # Isolated startup must find its management modules without app imports.
        output = subprocess.check_output([sys.executable, "-I", str(management / "manage.py"), "--help"], text=True)
        assert "--platform" in output
        setup_help = subprocess.check_output([sys.executable, "-I", str(management / "windows_setup.py"), "--help"], text=True)
        assert "uninstall" in setup_help
        inspected.append(True)
        (tmp_path / "output/ruuvihub-v2.1.1-windows-x64.exe").touch()
    # Keep check_output's subprocess.run intact: patch only the builder's module view.
    from types import SimpleNamespace
    monkeypatch.setattr(build_windows_installer, "subprocess", SimpleNamespace(run=compiler))
    result = build_windows_installer.build_installer("v2.1.1", payload, Path("iscc"), tmp_path / "output", "01" * 32)
    assert inspected and result.is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Inno Setup")
def test_windows_installer_compiles_management_uninstall_helper(tmp_path):
    from build_windows_installer import build_installer

    compiler = shutil.which("ISCC")
    if compiler is None:
        installed = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Inno Setup 6/ISCC.exe"
        if installed.is_file():
            compiler = str(installed)
    if compiler is None:
        pytest.skip("Inno Setup is not installed")
    # Compile only; never execute the synthetic installer or register a task.
    payload = tmp_path / "payload"
    (payload / "src").mkdir(parents=True)
    (payload / "runtime").mkdir()
    (payload / "runtime/python.exe").write_bytes(b"synthetic runtime fixture")
    (payload / "src/main.py").write_text("pass\n")
    (payload / "VERSION").write_text("v2.1.1")
    installer = build_installer("v2.1.1", payload, Path(compiler), tmp_path / "output", "01" * 32)
    assert installer.read_bytes().startswith(b"MZ")


@pytest.mark.parametrize("case", ["valid", "wrong-install", "command-arguments", "missing-capability", "keep-old"])
def test_windows_registered_uninstaller_validation(tmp_path, case):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is not installed")
    base = tmp_path / "hub"
    base.mkdir()
    exe = base / "unins000.exe"
    exe.touch()
    registration = {
        "InstallLocation": str(base if case != "wrong-install" else tmp_path),
        "UninstallString": f'"{exe}"' + (" /extra" if case == "command-arguments" else ""),
        "RuuviHubPurgeData": 0 if case in ("missing-capability", "keep-old") else 1,
    }
    config = tmp_path / "registration.json"
    config.write_text(json.dumps(registration), encoding="utf-8")
    test = tmp_path / "registry.ps1"
    test.write_text(r'''
param($Source, $Base, $Config, $Purge)
. $Source
$script:registration = Get-Content -LiteralPath $Config -Raw | ConvertFrom-Json
function Get-ItemProperty { return $script:registration }
try {
    $exe = Get-RuuviUninstaller $Base ($Purge -eq 'yes')
    @{accepted=$true; exe=$exe} | ConvertTo-Json -Compress
} catch { @{accepted=$false} | ConvertTo-Json -Compress }
''', encoding="utf-8")
    output = subprocess.check_output([
        powershell, "-NoProfile", "-File", str(test), str(SCRIPTS / "windows_manage.ps1"),
        str(base), str(config), "no" if case == "keep-old" else "yes",
    ], text=True, timeout=30)
    result = json.loads(output.splitlines()[-1])
    assert result["accepted"] == (case in ("valid", "keep-old"))


def test_windows_supervisor_releases_real_python_before_uninstall(tmp_path):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is not installed")
    management = tmp_path / "management"
    management.mkdir()
    (management / "manage.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "Path(__file__).with_name('pid').write_text(str(os.getpid()))\nraise SystemExit(20)\n",
    )
    test = tmp_path / "process.ps1"
    test.write_text(r'''
param($Source, $Base, $Python)
. $Source
function Get-RuuviRuntime { return $Python }
function Get-RuuviUninstaller { return 'registered.exe' }
function Start-Process {
    $childId = [int](Get-Content -LiteralPath (Join-Path $Base 'management/pid'))
    $child = Get-Process -Id $childId -ErrorAction SilentlyContinue
    if ($child) { throw 'Bundled Python is still running during uninstall' }
    return @{ExitCode=0}
}
exit (Start-RuuviMenu $Base (Join-Path $Base 'data'))
''', encoding="utf-8")
    completed = subprocess.run([
        powershell, "-NoProfile", "-File", str(test), str(SCRIPTS / "windows_manage.ps1"), str(tmp_path), sys.executable,
    ], capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
    assert "RuuviHub uninstalled." in completed.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="requires native CMD")
@pytest.mark.parametrize("exit_code", [0, 7])
def test_cmd_launcher_can_finish_after_uninstall_deletes_it(tmp_path, exit_code):
    base = tmp_path / "app with spaces"
    base.mkdir()
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    launcher = base / "ruuvihub-manage.cmd"
    shutil.copyfile(SCRIPTS / "windows_manage.cmd", launcher)
    (base / "management").mkdir()
    (base / "management/windows_manage.ps1").write_text(
        "param($BaseDir)\nRemove-Item -LiteralPath (Join-Path $BaseDir 'ruuvihub-manage.cmd')\n"
        f"exit {exit_code}\n",
    )
    completed = subprocess.run(
        [os.environ["COMSPEC"], "/d", "/c", str(launcher)], capture_output=True, text=True, timeout=30,
        env=os.environ | {"TEMP": str(temporary), "TMP": str(temporary)},
    )
    assert completed.returncode == exit_code, completed.stdout + completed.stderr
    assert not launcher.exists()
    assert "The batch file cannot be found" not in completed.stderr


@pytest.mark.parametrize("purge", [False, True])
def test_windows_supervisor_reselects_runtime_and_waits_for_python_before_uninstall(tmp_path, purge):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell is not installed")
    # Function seams replace OS discovery only. Exercise the real supervisor,
    # action dispatch, uninstall arguments and recovery loop in PowerShell.
    test = tmp_path / "test.ps1"
    test.write_text(r'''
param($Source, $Purge)
. $Source
$script:selection = 0
$script:menus = 0
$script:running = $false
$script:actions = [Collections.Generic.List[string]]::new()
function Get-RuuviRuntime($Base, $Data) { return "runtime-$script:selection" }
function Invoke-RuuviPython($Python, $Base, $Data, $Action) {
    if ($script:running) { throw 'Python parent remained running' }
    $script:running = $true
    try {
        $script:actions.Add("$Python/$Action")
        if ($Action -eq 'menu') {
            $script:menus++
            switch ($script:menus) { 1 {return 10}; 2 {return 11}; 3 {if ($Purge -eq 'yes') {return 21}; return 20} }
        }
        $script:selection++
        if ($Action -eq 'update') { return 1 } # failed update still reselects
        return 0
    } finally { $script:running = $false }
}
function Get-RuuviUninstaller($Base, $RemoveData) {
    if ($script:running) { throw 'Python is still running' }
    if ($RemoveData -ne ($Purge -eq 'yes')) { throw 'Purge choice lost' }
    return 'registered-uninstaller.exe'
}
function Start-Process($FilePath, $ArgumentList, [switch]$Wait, [switch]$PassThru) {
    if ($script:running -or -not $Wait -or -not $PassThru) { throw 'Invalid handoff' }
    if ($FilePath -ne 'registered-uninstaller.exe') { throw 'Wrong uninstaller' }
    $script:arguments = @($ArgumentList)
    return @{ExitCode=0}
}
$code = Start-RuuviMenu 'base' 'data'
@{code=$code; actions=@($script:actions.ToArray()); arguments=$script:arguments} | ConvertTo-Json -Compress
''', encoding="utf-8")
    completed = subprocess.run([
        powershell, "-NoProfile", "-File", str(test), str(SCRIPTS / "windows_manage.ps1"),
        "yes" if purge else "no",
    ], capture_output=True, text=True, timeout=30, check=True)
    result = json.loads(completed.stdout.splitlines()[-1])
    assert result["code"] == 0
    assert result["actions"] == [
        "runtime-0/menu", "runtime-0/update", "runtime-1/menu", "runtime-1/revert", "runtime-2/menu",
    ]
    assert result["arguments"][-1] == ("/PURGEDATA=1" if purge else "/PURGEDATA=0")


@pytest.mark.skipif(sys.platform != "linux", reason="uses the Pi system Python path")
@pytest.mark.parametrize("choice, option", [(20, "--keep-data"), (21, "--purge-data")])
def test_pi_launcher_runs_only_actions_through_sudo(tmp_path, choice, option):
    base = tmp_path / "hub"
    tools = base / "tools"
    tools.mkdir(parents=True)
    launcher = base / "ruuvihub-manage"
    shutil.copyfile(SCRIPTS / "ruuvihub-manage.sh", launcher)
    (tools / "manage.py").write_text(f'''
from pathlib import Path
import sys
state = Path(__file__).parent / 'menus'
count = int(state.read_text()) if state.exists() else 0
state.write_text(str(count + 1))
sys.exit([10, 11, {choice}][count])
''')
    (tools / "pi_update.py").write_text("pass\n")
    commands = tmp_path / "commands"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    sudo = fake_bin / "sudo"
    sudo.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$COMMAND_LOG"\nexec "$@"\n')
    sudo.chmod(0o755)
    subprocess.run(["bash", str(launcher)], check=True, timeout=30, env=os.environ | {
        "PATH": str(fake_bin) + os.pathsep + os.environ["PATH"], "COMMAND_LOG": str(commands),
    })
    lines = commands.read_text().splitlines()
    assert len(lines) == 3
    assert lines[0].endswith(f"--base-dir {base} update")
    assert lines[1].endswith(f"--base-dir {base} revert")
    assert lines[2].endswith(f"uninstall {option}")
    assert all("manage.py" not in line for line in lines)


@pytest.mark.skipif(sys.platform != "linux", reason="Pi management uses POSIX file ownership")
def test_pi_tools_refresh_is_complete_and_preserves_the_installed_key(tmp_path):
    from pi_management import FILES, MODULES, refresh_from_release, write_tools

    tools = tmp_path / "tools"
    payload = {name: name.encode() for name in FILES}
    write_tools(tools, payload)
    launcher = tmp_path / "ruuvihub-manage"
    assert launcher.stat().st_mode & 0o111
    release = tmp_path / "releases/v2.1.1"
    scripts = release / "scripts"
    scripts.mkdir(parents=True)
    for name in MODULES:
        (scripts / name).write_bytes(b"new:" + name.encode())
    refresh_from_release(tmp_path, release, b"trusted key")
    assert (tools / "release-public.hex").read_bytes() == b"trusted key"
    assert (tools / "manage.py").read_bytes() == b"new:manage.py"
    assert launcher.read_bytes() == b"new:ruuvihub-manage.sh"
    assert not list(tmp_path.rglob(".management-*"))
    before = {path.name: path.read_bytes() for path in tools.iterdir()}
    (scripts / "manage.py").unlink()
    with pytest.raises(FileNotFoundError):
        refresh_from_release(tmp_path, release, b"other")
    assert before == {path.name: path.read_bytes() for path in tools.iterdir()}


@pytest.mark.skipif(sys.platform != "linux", reason="Pi bootstrap requires Linux")
def test_existing_pi_tools_refresh_checks_key_and_does_not_switch_or_stop_service(tmp_path, monkeypatch):
    import pi_bootstrap

    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "release-public.hex").write_bytes(b"01" * 32)
    payload = {name: (SCRIPTS / name).read_bytes() for name in pi_bootstrap._TOOLS if name != "release-public.hex"}
    payload["release-public.hex"] = b"02" * 32
    monkeypatch.setattr(pi_bootstrap, "_require_trusted_path", lambda path: None)
    monkeypatch.setattr(pi_bootstrap, "_service_user", lambda base: "nobody")
    monkeypatch.setattr(pi_bootstrap, "_check_legacy_processes", lambda: None)
    monkeypatch.setattr(pi_bootstrap, "_systemctl", lambda *args: pytest.fail("service changed"))
    with pytest.raises(ValueError, match="trust anchor"):
        pi_bootstrap.refresh_tools(tmp_path, payload)
    assert not (tmp_path / "ruuvihub-manage").exists()
    payload["release-public.hex"] = b"01" * 32
    pi_bootstrap.refresh_tools(tmp_path, payload)
    assert (tools / "manage.py").read_bytes() == (SCRIPTS / "manage.py").read_bytes()
