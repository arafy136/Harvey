@echo off
setlocal
cd /d "%~dp0backend"

if not exist ".venv\Scripts\python.exe" (
    echo Harvey's local Python environment was not found.
    echo Expected: backend\.venv\Scripts\python.exe
    pause
    exit /b 1
)

".venv\Scripts\python.exe" "scripts\run_harvey.py"

echo.
echo Harvey stopped. Press any key to close this window.
pause >nul
