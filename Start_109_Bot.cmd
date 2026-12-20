@echo off
setlocal
cd /d "%~dp0" || goto failed
echo 109 Bot - Windows build
echo Close the previous 109 Bot from the system tray before starting.
set "PY=build\venv\Scripts\python.exe"
if exist "%PY%" goto packages
where py >nul 2>nul && py -3.11 -m venv build\venv
if not exist "%PY%" python -m venv build\venv
if not exist "%PY%" goto failed
:packages
"%PY%" -m pip install -r requirements.txt pyinstaller || goto failed
"%PY%" -m navisphere.app.build --local || goto failed
echo Ready: build\app\109 Bot.exe
start "" "build\app\109 Bot.exe"
exit /b 0
:failed
echo Build failed. Check Python 3.11, internet connection and the error above.
pause
exit /b 1
