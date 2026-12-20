"""Сборка программы: `python -m navisphere.app.build` из папки проекта.

Программа — один файл `109 Bot.exe`, без папки с библиотеками рядом: её кладут на рабочий стол
и запускают как обычную программу. При запуске она распаковывается во временную папку (пара
секунд), движок — тот же exe с `--worker` — берёт ту же распаковку, а не делает свою. Настройки
и память о грузах лежат в папке бота (`install_home.app_home`), не рядом с exe.

Запущенную программу заменить нельзя: сначала закрыть её, потом `install`.
"""

from __future__ import annotations

import ctypes
import importlib.util
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from ..brand import APP_NAME, EXE_NAME

NAME = APP_NAME
# Что подгружается не обычным import и само PyInstaller не находит.
HIDDEN = ("clr", "navisphere.app.window", "navisphere.app.first_run", "navisphere.app.main",
          "navisphere.launcher", "navisphere.desktop", "navisphere.app.engine_control")
# Рабочий стол Windows (KNOWNFOLDERID): может быть перенесён, например в OneDrive.
FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"


def command(root: Path) -> list[str]:
    webview = Path(importlib.util.find_spec("webview").origin).parent / "lib"
    parts = [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--name", NAME,
             "--icon", str(root / "assets" / "navisphere.ico"),
             "--collect-all", "playwright", "--collect-data", "tzdata",
             "--collect-all", "pythonnet", "--collect-all", "clr_loader",
             "--add-data", f"{root / 'assets'};assets",
             "--add-data", f"{webview};webview_lib",
             "--distpath", str(root / "build" / "app"),
             "--workpath", str(root / "build" / "work-app"),
             "--specpath", str(root / "build"), "--noconfirm"]
    for name in HIDDEN:
        parts += ["--hidden-import", name]
    return parts + [str(root / "run_app.py")]


def built(root: Path) -> Path:
    return root / "build" / "app" / EXE_NAME


def install(root: Path, target: Path) -> Path:
    """Кладёт собранный exe в `target` (обычно рабочий стол) вместо прежнего."""
    target.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy2(built(root), target / EXE_NAME))


def desktop() -> Path:
    """Рабочий стол этого человека, даже если Windows перенесла его в другое место."""
    try:
        guid = uuid.UUID(FOLDERID_DESKTOP)
        raw = (ctypes.c_byte * 16).from_buffer_copy(guid.bytes_le)
        path = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(raw), 0, None,
                                                      ctypes.byref(path)) == 0:
            try:
                return Path(path.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(path)
    except (AttributeError, OSError, ValueError):
        pass
    return Path.home() / "Desktop"


def main() -> int:
    root = Path.cwd()
    code = subprocess.call(command(root))
    if code:
        return code
    print("Собрано:", built(root))
    if "--local" not in sys.argv[1:]:
        print("Положено:", install(root, desktop()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
