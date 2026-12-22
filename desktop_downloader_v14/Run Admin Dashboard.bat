@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Admin dashboard setup has not been installed.
    echo Run "Setup Admin Dashboard.bat" once.
    pause
    exit /b 1
)
    ".venv\Scripts\python.exe" tools\run_admin_dashboard.py
