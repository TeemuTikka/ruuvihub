@echo off
setlocal DisableDelayedExpansion
if "%~1"=="--temporary" goto supervise
rem Transfer batch execution to TEMP before uninstall can delete this file.
rem Do not CALL the copy: returning to this removed batch would fail in CMD.
set "RUUVIHUB_MANAGE_ENTRY=%~f0"
set "RUUVIHUB_MANAGE_COPY="
for /f "delims=" %%T in ('%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $path=Join-Path ([IO.Path]::GetTempPath()) ('ruuvihub-manage-'+[guid]::NewGuid().ToString('N')+'.cmd'); Copy-Item -LiteralPath $env:RUUVIHUB_MANAGE_ENTRY -Destination $path; $path"') do set "RUUVIHUB_MANAGE_COPY=%%T"
if not defined RUUVIHUB_MANAGE_COPY exit /b 1
"%RUUVIHUB_MANAGE_COPY%" --temporary "%~dp0."
exit /b 1
:supervise
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~2\management\windows_manage.ps1" -BaseDir "%~2"
exit /b %ERRORLEVEL%
