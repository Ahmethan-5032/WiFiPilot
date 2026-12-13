@echo off
setlocal
cd /d "%~dp0"
where pyw >nul 2>&1
if not errorlevel 1 (
  start "" pyw -3 "%~dp0wifipilot.py"
  exit /b
)
where pythonw >nul 2>&1
if not errorlevel 1 (
  start "" pythonw "%~dp0wifipilot.py"
  exit /b
)
echo Windowed Python launcher not found. Use Baslat.cmd.
pause
