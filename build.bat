@echo off
setlocal
cd /d "%~dp0"
call start.bat --setup
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools/update_release.ps1" %*
exit /b %errorlevel%
