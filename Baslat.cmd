@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%~dp0wifipilot.py"
  if not errorlevel 1 exit /b 0
  pause
  exit /b 1
)
where python >nul 2>&1
if not errorlevel 1 (
  python "%~dp0wifipilot.py"
  if not errorlevel 1 exit /b 0
  pause
  exit /b 1
)
echo Python 3.10+ not found. Install from python.org/downloads/windows/ then run again.
pause
