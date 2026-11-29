@echo off
setlocal DisableDelayedExpansion
rem Parse the complete block before uninstall can remove this batch file.
(
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0management\windows_manage.ps1" -BaseDir "%~dp0."
exit /b
)
