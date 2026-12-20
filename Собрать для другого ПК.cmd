@echo off
REM 109 Bot: make release9Bot.zip for another PC (program, sources, installer, routes).
cd /d "%~dp0"
py -3.11 -m navisphere.release --ask
echo.
pause
