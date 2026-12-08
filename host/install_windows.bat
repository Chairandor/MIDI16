@echo off
cd /d "%~dp0"
set "PY_CMD=py -3"
py -3.11 --version >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3.11"
py -3.12 --version >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3.12"
%PY_CMD% -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Installation complete. Run start_windows.bat.
pause
exit /b 0
:failed
echo Installation failed. Read the error above and the Chinese README.
pause
exit /b 1
