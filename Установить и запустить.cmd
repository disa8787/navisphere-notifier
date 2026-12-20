@echo off
REM 109 Bot: install what is missing on this PC and start the program.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\setup_windows.ps1" %*
echo.
pause
