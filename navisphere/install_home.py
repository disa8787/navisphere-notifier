"""Где бот жил в прошлый раз — чтобы обновление в новую папку не теряло входы.

При каждом запуске бот пишет в %LOCALAPPDATA%\\NavisphereBot\\install.json, из
какой папки он работает и где профиль его Chrome. Новую версию часто
распаковывают в другую папку: тогда она находит прошлую, переносит настройки
и память о грузах, а профиль Chrome (входы на биржи) берёт прежний — не копируя
и ничего в нём не меняя.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
from pathlib import Path

LOG = logging.getLogger(__name__)

# Что переезжает в новую папку. Профиль Chrome не копируется — на него ссылаемся.
CARRY = (".env", "search.json", "seen_loads.json", "routes.json", "alert_state.json",
         "menu_key.txt", "vercel_site.json", "quiet_digest.json", "pause.json",
         "gchat_key.txt", "recent_loads.jsonl", "autologin.json")
PROFILE_KEY = "CHROME_PROFILE_DIR"
# Папку с настройками окно передаёт движку этой переменной (её же читает `Config.load`).
HOME_ENV = "NAVISPHERE_HOME"
# Папку бота рядом с exe (например, распакованный архив) выдаёт search.json. Не .env: он
# бывает у многих программ — на рабочем столе может лежать чужой.
SETTINGS_MARK = "search.json"
# Сборка папкой держит библиотеки здесь, рядом с exe (или прямо рядом с ним).
LIBRARY_DIR = "_internal"
# Своя папка программы одним файлом на новом компьютере — не рабочий стол, где лежит exe.
NEW_HOME = ("NavisphereBot", "home")


def home_file() -> Path:
    override = os.environ.get("NAVISPHERE_INSTALL_FILE")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "NavisphereBot" / "install.json"


def app_home() -> Path:
    """Папка с настройками бота: .env, search.json, память о грузах, журналы.

    Из исходников — текущая папка. Сборка папкой (exe + _internal) — рядом с exe, как раньше.
    Программа одним файлом лежит где угодно (обычно на рабочем столе): рядом с ней — только
    если там лежит search.json, иначе прежняя папка бота из install.json, а на новом
    компьютере — своя папка в %LOCALAPPDATA%. Так на рабочий стол не сыплются файлы.
    """
    override = os.environ.get(HOME_ENV)
    if override:
        return Path(override)
    if not getattr(sys, "frozen", False):
        return Path.cwd()
    exe_dir = Path(sys.executable).resolve().parent
    if not single_file(exe_dir) or (exe_dir / SETTINGS_MARK).is_file():
        return exe_dir
    known = remembered()
    if known is not None:
        return known
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base).joinpath(*NEW_HOME)


def single_file(exe_dir: Path) -> bool:
    """Программа одним файлом: распакована во временную папку, а не лежит рядом с exe.

    Не «exe выше временной папки»: exe в корне профиля лежит выше %TEMP%, но это всё равно
    один файл. Сборку папкой выдают её библиотеки — в `_internal` рядом с exe или рядом.
    """
    exe_dir = Path(exe_dir).resolve()
    unpacked = Path(getattr(sys, "_MEIPASS", exe_dir)).resolve()
    return unpacked not in (exe_dir, exe_dir / LIBRARY_DIR)


def remembered() -> Path | None:
    """Папка, где бот работал в прошлый раз, — если настройки там на месте."""
    try:
        data = json.loads(home_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    folder = Path(str(data.get("app_dir") or "")) if isinstance(data, dict) else Path("")
    if not str(folder) or str(folder) == "." or not (folder / ".env").is_file():
        return None
    return folder


def remember(app_dir: Path, profile_dir: Path) -> None:
    """Запоминает текущую папку бота и его профиль Chrome."""
    target = home_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"app_dir": str(Path(app_dir).resolve()),
                                      "profile": str(Path(profile_dir).resolve())},
                                     ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        LOG.debug("Не записал, где живёт бот: %s", exc)


def previous(app_dir: Path) -> Path | None:
    """Прошлая папка бота с настройками, если это не текущая."""
    try:
        data = json.loads(home_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    old = Path(str(data.get("app_dir") or ""))
    if not str(old) or not (old / ".env").is_file():
        return None
    try:
        if old.resolve() == Path(app_dir).resolve():
            return None
    except OSError:
        return None
    return old


def move_in(old: Path, new: Path) -> list[str]:
    """Переносит настройки из прошлой папки. Профиль Chrome остаётся прежним."""
    moved = []
    for name in CARRY:
        source = Path(old) / name
        if source.is_file() and not (Path(new) / name).exists():
            shutil.copy2(source, Path(new) / name)
            moved.append(name)
    backups = Path(old) / "backups"
    if backups.is_dir() and not (Path(new) / "backups").exists():
        shutil.copytree(backups, Path(new) / "backups")
        moved.append("backups")
    env = Path(new) / ".env"
    if env.is_file():
        env.write_text(_pinned_profile(env.read_text(encoding="utf-8"), Path(old)),
                       encoding="utf-8")
    return moved


def _pinned_profile(text: str, old: Path) -> str:
    """Путь к профилю Chrome — абсолютный, на прежнюю папку: входы те же."""
    lines, found = [], False
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == PROFILE_KEY:
            found = True
            path = Path(value.strip() or "chrome-profile")
            line = f"{PROFILE_KEY}={path if path.is_absolute() else old / path}"
        lines.append(line)
    if not found and (old / "chrome-profile").is_dir():
        lines.append(f"{PROFILE_KEY}={old / 'chrome-profile'}")
    return "\n".join(lines) + "\n"
