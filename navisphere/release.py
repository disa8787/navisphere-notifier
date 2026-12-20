"""Архив программы для другого компьютера: распаковал — запустил установщик — работает.

Внутри:
* готовая программа — один файл `109 Bot.exe`, если она собрана, — ей ничего не нужно;
* исходники и `Установить и запустить.cmd` (`deploy/setup_windows.ps1`): он скачает и поставит
  что нужно — WebView2, cloudflared, а если готовая программа не запустится (её не пустил
  антивирус или её нет в архиве) — Python 3.11 и пакеты; сделает ярлык и запустит;
* направления поиска (`search.json`) и образец настроек.

Личное — память о показанных грузах, журналы, входы на биржи — остаётся здесь. `.env` с
токеном бота едет, только если об этом попросили (`--with-env`): со входами на биржи на
новом компьютере всё равно входить заново.

Запуск: «Собрать для другого ПК.cmd» или `python -m navisphere.release [--with-env|--ask]`.
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path

from .brand import EXE_NAME
from .tunnel import program_path

LOG = logging.getLogger(__name__)

FOLDER_NAME = "109Bot"
INSTALLER = "Установить и запустить.cmd"
# Прежняя сборка папкой: рядом с exe лежала папка с библиотеками — без неё exe не запустится.
LIBRARY_DIR = "_internal"
# Исходники и установщик: из них программа ставится и без готового exe.
SOURCES = ("navisphere", "run_app.py", "run_bot.py", "Navisphere.pyw", "requirements.txt",
           "assets", "deploy", INSTALLER, "Включить автозапуск.cmd")
# Что едет вместе с программой, если лежит в папке проекта.
SHIPPED = ("search.json", ".env.example")
# Что не уезжает никогда: входы и состояние этого компьютера (`.env` — только по просьбе).
PRIVATE = (".env", "chrome-profile", "seen_loads.json", "status.json", "menu.json",
           "alert_state.json", "routes.json", "storage_state.json",
           "api_ch.json", "api_uber.json", "menu_key.txt", "vercel_site.json", "pause.json", "logs",
           "gchat_key.txt", "gchat_state.json", "gchat-extension", "quiet_digest.json", "backups",
           "recent_loads.jsonl", "autologin.json", ".venv")
SKIPPED = shutil.ignore_patterns("__pycache__", "*.pyc", *PRIVATE)

INSTRUCTIONS = """\
109 Bot — новые грузы с бирж в Telegram
=======================================

1. Распакуйте архив в обычную папку (например, на рабочий стол). Из архива не запускайте.

2. Запустите «Установить и запустить.cmd» (двойной щелчок).
   Если Windows покажет «Система Windows защитила ваш компьютер» —
   «Подробнее» → «Выполнить в любом случае».
   Установщик сам скачает и поставит, чего не хватает:
   * WebView2 — движок окна программы (в Windows 11 обычно уже есть);
   * cloudflared — без него меню бота не откроется из Telegram;
   * если готовая программа не запустится (её не пустил антивирус) — Python 3.11 и пакеты
     программы, это пара минут и около 150 МБ.
   Нужен интернет. Права администратора не нужны. На рабочем столе появится ярлык «109 Bot»,
   а в конце установщик спросит, запускать ли бота при входе в Windows.

3. Первый запуск. Программа спросит токен Telegram-бота (его выдаёт @BotFather,
   строка вида 123456:ABC…), а потом попросит открыть этого бота в Telegram
   и отправить ему /start — так она узнает, куда слать грузы.
   Настройки сохранятся в файл .env рядом с программой.{env_note}

4. Откроется окно программы. Вверху — разделы «Панель» и «Браузер»:
   * Браузер — встроенный, со вкладкой каждой биржи. Войдите в каждую биржу один
     раз: входы, куки и кэш хранятся в своей папке и переживают перезапуски.
   * Панель — грузы, маршруты (с картой), биржи, правила, настройки, журнал.
   Если сайт попросит код из SMS или почты, бот напишет в Telegram — ответьте ему
   кодом, он введёт его сам. Капчу бот не проходит: это вы.

5. Крестик прячет окно в значок рядом с часами — бот продолжает работать.
   Выйти — правой кнопкой по значку → «Выход».

Нужна 64-битная Windows 10 или 11.

Важно
-----
* Один токен бота — одна запущенная копия. Если бот с этим токеном уже работает на
  другом компьютере, выключите его там или создайте в @BotFather отдельного бота (/newbot).
* Компьютер должен оставаться включённым: выключенный не ищет грузы, а вход на
  некоторых биржах за долгий простой кончается.
* Обновление: выйдите из программы, распакуйте новый архив поверх этой папки и снова
  запустите «Установить и запустить.cmd». Настройки, маршруты и входы на биржи сохранятся.
"""

ENV_NOTE = """
   В этом архиве уже лежат настройки Telegram (.env) — программа сразу начнёт работать.
   Архив с токеном никому не передавайте."""


def assemble(root: Path, target: Path, *, exe: Path | None, tunnel: str,
             with_env: bool = False) -> list[Path]:
    """Собирает папку `target` заново. Возвращает положенные в неё файлы и папки."""
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    placed: list[Path] = []
    if exe is not None and exe.is_file():
        placed.append(Path(shutil.copy2(exe, target / EXE_NAME)))
        libraries = exe.parent / LIBRARY_DIR
        if libraries.is_dir():
            placed.append(Path(shutil.copytree(libraries, target / LIBRARY_DIR)))
    else:
        LOG.warning("Готовой программы (%s) нет — на другом компьютере установщик поставит "
                    "Python и пакеты", EXE_NAME)
    if tunnel:
        name = Path(tunnel).stem.lower() + Path(tunnel).suffix.lower()
        placed.append(Path(shutil.copy2(tunnel, target / name)))
    else:
        LOG.warning("cloudflared не найден: на другом компьютере его скачает установщик")

    for name in SOURCES + SHIPPED + ((".env",) if with_env else ()):
        source = root / name
        if source.is_dir():
            placed.append(Path(shutil.copytree(source, target / name, ignore=SKIPPED)))
        elif source.is_file():
            placed.append(Path(shutil.copy2(source, target / name)))

    guide = target / "ЗАПУСК.txt"
    guide.write_text(INSTRUCTIONS.format(env_note=ENV_NOTE if with_env else ""),
                     encoding="utf-8-sig")
    placed.append(guide)
    return placed


def pack(target: Path) -> Path:
    """Zip рядом с папкой: его удобно переслать одним файлом."""
    archive = shutil.make_archive(str(target), "zip", root_dir=target.parent,
                                  base_dir=target.name)
    return Path(archive)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path.cwd()
    if not (root / "navisphere").is_dir() or not (root / INSTALLER).is_file():
        LOG.error("Запускайте из папки программы: здесь нет navisphere\\ и «%s»", INSTALLER)
        return 2
    with_env = "--with-env" in args
    if "--ask" in args and (root / ".env").is_file():
        answer = input("Положить в архив настройки Telegram (.env с токеном бота)?\n"
                       "Тогда на новом компьютере вводить токен не придётся, но такой архив\n"
                       "нельзя никому давать. Положить? [д/Н]: ")
        with_env = answer.strip().lower() in ("д", "да", "y", "yes")
    target = root / "release" / FOLDER_NAME
    # Свежая сборка (`python -m navisphere.app.build`), иначе exe из папки проекта.
    exe = next((path for path in (root / "build" / "app" / EXE_NAME, root / EXE_NAME)
                if path.is_file()), None)
    placed = assemble(root, target, exe=exe,
                      tunnel=program_path(), with_env=with_env)
    archive = pack(target)
    LOG.info("Папка: %s (%s шт.)", target, len(placed))
    LOG.info("Архив для другого компьютера: %s (%.0f МБ)%s", archive,
             archive.stat().st_size / 2**20, " — с токеном бота" if with_env else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
