@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Run install_windows.bat first.
  pause
  exit /b 1
)
set PYGAME_HIDE_SUPPORT_PROMPT=1
.venv\Scripts\python.exe -B pad_app.py
if errorlevel 1 pause
