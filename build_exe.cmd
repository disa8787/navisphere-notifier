@echo off
REM Сборка NavisphereBot.exe. Exe кладётся рядом с .env и search.json,
REM чтобы настройки и память о показанных грузах были общими с CLI.
cd /d "%~dp0"
python -m PyInstaller ^
  --onefile ^
  --console ^
  --name NavisphereBot ^
  --collect-all playwright ^
  --collect-data tzdata ^
  --distpath . ^
  --workpath build\work ^
  --specpath build ^
  --noconfirm ^
  run_bot.py
