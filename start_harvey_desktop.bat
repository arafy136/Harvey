@echo off
setlocal
cd /d "%~dp0backend"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Harvey's local Python environment was not found.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "scripts\harvey_desktop.py"
