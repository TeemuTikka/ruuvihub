# A supervisor, not a Python parent: all bundled Python has exited before uninstall.
param([string]$BaseDir)
$ErrorActionPreference = 'Stop'

function Get-RuuviRuntime([string]$Base, [string]$Data) {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $task = Get-ScheduledTask -TaskPath '\' -TaskName ('RuuviHub-' + $sid) -ErrorAction SilentlyContinue
    if (-not $task -or @($task.Actions).Count -ne 1) {
        throw 'No supported managed RuuviHub task. Repair/reinstall or follow the legacy handoff instructions.'
    }
    $action = $task.Actions[0]
    $version = Split-Path -Leaf $action.WorkingDirectory
    if ($version -cnotmatch '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
        throw 'The selected release is not a stable managed version.'
    }
    $release = Join-Path $Base "releases\$version"
    $expectedArgs = '-I -B "' + (Join-Path $release 'run.py') + '" --data-dir "' + $Data + '"'
    if ($action.WorkingDirectory -cne $release -or
        $action.Execute -cne (Join-Path $release 'runtime\python.exe') -or
        $action.Arguments -cne $expectedArgs) {
        throw 'The task does not match this managed installation. No changes were made.'
    }
    foreach ($path in @($Base, (Join-Path $Base 'releases'), $release, (Join-Path $release 'runtime'))) {
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Linked application directories are unsupported.'
        }
    }
    if ((Get-Content -LiteralPath (Join-Path $release 'VERSION') -Raw).Trim() -cne $version) {
        throw 'The selected release VERSION does not match the task.'
    }
    $python = Join-Path $release 'runtime\python-console.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { $python = Join-Path $release 'runtime\python.exe' }
    return $python
}

function Invoke-RuuviPython([string]$Python, [string]$Base, [string]$Data, [string]$Action) {
    & $Python -I -B (Join-Path $Base 'management\manage.py') --platform windows --base-dir $Base --data-dir $Data --action $Action | Out-Host
    return $LASTEXITCODE
}

function Get-RuuviUninstaller([string]$Base, [bool]$Purge) {
    $registration = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\RuuviHub.User_is1'
    if ([IO.Path]::GetFullPath($registration.InstallLocation).TrimEnd('\') -ine $Base) {
        throw 'The registered uninstaller belongs to a different installation.'
    }
    if ($registration.UninstallString -notmatch '^"([^"]+)"$') {
        throw 'Unsupported registered uninstall command. Repair/reinstall RuuviHub.'
    }
    $exe = $Matches[1]
    if ((Split-Path -Parent $exe) -ine $Base -or (Split-Path -Leaf $exe) -notmatch '^unins[0-9]+\.exe$' -or
        -not (Test-Path -LiteralPath $exe -PathType Leaf)) {
        throw 'The registered RuuviHub uninstaller could not be verified.'
    }
    if ($Purge -and $registration.RuuviHubPurgeData -ne 1) {
        throw 'This uninstaller does not support confirmed data purging. Repair/reinstall a current release first.'
    }
    return $exe
}

function Start-RuuviMenu([string]$Base, [string]$Data) {
    while ($true) {
        $python = Get-RuuviRuntime $Base $Data
        $choice = Invoke-RuuviPython $python $Base $Data 'menu'
        switch ($choice) {
            0 { return 0 }
            { $_ -in 10, 11 } {
                $action = if ($choice -eq 10) { 'update' } else { 'revert' }
                $result = Invoke-RuuviPython $python $Base $Data $action
                if ($result -ne 0) { Write-Host 'Action failed. Checking the selected installation again.' }
                # Always rediscover the runtime, including after automatic recovery.
            }
            { $_ -in 20, 21 } {
                try {
                    $exe = Get-RuuviUninstaller $Base ($choice -eq 21)
                    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/PURGEDATA=0')
                    if ($choice -eq 21) { $arguments[3] = '/PURGEDATA=1' }
                    # Invoke-RuuviPython has returned: no menu Python holds runtime files.
                    $process = Start-Process -FilePath $exe -ArgumentList $arguments -Wait -PassThru
                    if ($process.ExitCode -eq 0) { Write-Host 'RuuviHub uninstalled.'; return 0 }
                    Write-Host ('Uninstall failed with code ' + $process.ExitCode)
                } catch { Write-Host $_.Exception.Message }
            }
            default { return 1 }
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        $base = [IO.Path]::GetFullPath($BaseDir).TrimEnd('\')
        $data = Join-Path $env:LOCALAPPDATA 'RuuviHub'
        exit (Start-RuuviMenu $base $data)
    } catch { Write-Host ('RuuviHub management: ' + $_.Exception.Message); exit 1 }
}
