@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%~dp0wifipilot.py" --check-system
  goto done
)
where python >nul 2>&1
if not errorlevel 1 (
  python "%~dp0wifipilot.py" --check-system
  goto done
)
echo Python 3.10+ required for source mode.
pause
exit /b 1
:done
set "RESULT=%ERRORLEVEL%"
echo System check exit code: %RESULT%
echo Report: %LOCALAPPDATA%\WiFiPilot\system-check.txt
pause
exit /b %RESULT%
