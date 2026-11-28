@echo off
setlocal
cd /d "%~dp0"
call start.bat --setup
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --name AccRe-CapCut-Manager-V4.3 --icon assets\accre.ico ^
    --collect-data tzdata --collect-data playwright main.py
if errorlevel 1 exit /b 1
echo Built dist\AccRe-CapCut-Manager-V4.3.exe
