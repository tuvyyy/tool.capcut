@echo off
setlocal
cd /d "%~dp0"
set "ACCRE_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%ACCRE_PY%" (
    where uv >nul 2>&1
    if not errorlevel 1 (
        uv venv --python 3.12 .venv
    ) else (
        py -3.12 -m venv .venv
    )
    if errorlevel 1 goto failed
)
"%ACCRE_PY%" -c "from PySide6 import QtCore, QtWidgets; import sqlalchemy, openpyxl, playwright, win32job, PyInstaller, tzdata" >nul 2>&1
if errorlevel 1 (
    where uv >nul 2>&1
    if not errorlevel 1 (
        uv pip install --python "%ACCRE_PY%" -r requirements.txt
    ) else (
        "%ACCRE_PY%" -m pip install -r requirements.txt
    )
    if errorlevel 1 goto failed
)
if /i "%~1"=="--setup" exit /b 0
"%ACCRE_PY%" main.py %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo AccRe could not start. Check the messages above and Python 3.12 setup.
exit /b 1
