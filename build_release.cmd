@echo off
REM Same as the new builder: release\109Bot.zip for another PC.
cd /d "%~dp0"
py -3.11 -m navisphere.release --ask
echo.
pause
