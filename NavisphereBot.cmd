@echo off
title NavisphereBot
cd /d "%~dp0"
rem The same bot as NavisphereBot.exe, run from source by the signed Python 3.11.
py -3.11 run_bot.py
echo.
echo Bot stopped. You can close this window.
pause
