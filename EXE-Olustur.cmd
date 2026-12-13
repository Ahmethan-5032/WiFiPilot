@echo off
call "%~dp0Kur.cmd" --build-only
exit /b %ERRORLEVEL%
