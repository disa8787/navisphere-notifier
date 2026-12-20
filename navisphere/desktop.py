"""Navisphere на компьютере: один запуск — бот в фоне и окно с меню.

Ярлык «Navisphere» запускает бота (если он ещё не работает и Telegram настроен) и открывает
окно: те же вкладки, что в Telegram, плюс «Настройки». Бот — отдельный процесс без консоли:
окно можно закрыть, а грузы продолжат приходить; при закрытии окно спрашивает, остановить
ли бота. С ключом `--background` (автозапуск при входе в Windows) поднимается только бот.

Окно — WebView2 через pywebview, страница — `webui.PAGE`. Сервер меню у окна свой: только
этот компьютер, случайный порт, туннель на него не ведёт — поэтому «Настройки» есть только тут.
"""

from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Callable

from . import bot_control, env_settings
from .brand import APP_NAME
from .config import load_env_file
from .errors import ConfigError
from .webapi import Api
from .webserver import MenuServer, stored_key

LOG = logging.getLogger(__name__)

TITLE = APP_NAME
WINDOW_SIZE = (1180, 860)
MIN_SIZE = (420, 600)
APP_ID = "Navisphere.Settings"
BACKGROUND_FLAG = "--background"
ID_YES, ID_NO = 6, 7
MB_YESNOCANCEL, MB_ICONQUESTION, MB_DEFBUTTON2 = 0x03, 0x20, 0x100
MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000
CLOSE_QUESTION = ("Бот продолжит искать грузы в фоне, даже когда окно закрыто.\n\n"
                  "Остановить бота тоже?\n\n"
                  "Да — остановить бота и закрыть.\n"
                  "Нет — закрыть только окно, бот работает.\n"
                  "Отмена — оставить окно открытым.")


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = project_root()
    _setup_logging(root)
    state = ensure_bot(root)
    LOG.info("Бот: %s", state)
    if BACKGROUND_FLAG in args:
        return 0
    _own_taskbar_icon()
    _open_window(root, first_tab="settings" if state == "needs-settings" else "")
    return 0


def ensure_bot(root: Path) -> str:
    """Бот работает — хорошо; нет — запускает, если есть с чем: токен и чат Telegram."""
    if bot_control.bot_processes(root):
        return "running"
    values = env_settings.read_values(root)
    if not (values.get("TELEGRAM_BOT_TOKEN") and values.get("TELEGRAM_CHAT_ID")):
        return "needs-settings"
    try:
        bot_control.start(root)
    except ConfigError as exc:
        LOG.warning("Бота не запустил: %s", exc)
        return "failed"
    return "started"


def may_close(root: Path, *, ask: Callable[[str], int] | None = None) -> bool:
    """Закрывается окно: бот работает — спросить, останавливать ли его. False — не закрывать."""
    if not bot_control.bot_processes(root):
        return True
    answer = (ask or _ask)(CLOSE_QUESTION)
    if answer == ID_YES:
        bot_control.stop(root)
        return True
    return answer == ID_NO


def build_server(root: Path, *, bot=None) -> MenuServer:
    """Сервер меню для окна: с вкладкой «Настройки» и на свободном порту.

    :param bot: чем управлять кнопками «Бот» (по умолчанию — фоновый бот `bot_control`).
    """
    load_env_file(root)
    search = Path(os.environ.get("SEARCH_CONFIG_PATH") or "search.json")
    search = search if search.is_absolute() else root / search
    seen = Path(os.environ.get("SEEN_STORE_PATH") or "seen_loads.json")
    seen = seen if seen.is_absolute() else root / seen
    status = seen.with_name("status.json")
    api = Api(search_path=search, status_path=status,
              key=stored_key(status.with_name("menu_key.txt")),
              routes_path=search.with_name("routes.json"),
              bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
              chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""), admin=True, bot=bot)
    return MenuServer(api, port=0)


def _open_window(root: Path, *, first_tab: str = "") -> None:
    server = build_server(root)
    server.start()
    LOG.info("Окно открыто")
    try:
        import webview  # noqa: PLC0415 — нужен только окну

        url = server.menu_url + (f"&tab={first_tab}" if first_tab else "")
        window = webview.create_window(TITLE, url, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
                                       min_size=MIN_SIZE, background_color="#0e1014")
        window.events.closing += lambda: may_close(root)
        webview.start(private_mode=False, storage_path=str(_storage()),
                      icon=str(root / "assets" / "navisphere.ico"))
    finally:
        server.stop()
        LOG.info("Окно закрыто")


def _ask(text: str) -> int:
    return ctypes.windll.user32.MessageBoxW(
        None, text, TITLE,
        MB_YESNOCANCEL | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND)


def _storage() -> Path:
    """Где окно помнит вкладку и тему: отдельно от браузера бота."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    folder = Path(base) / "NavisphereBot" / "settings-window"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _setup_logging(root: Path) -> None:
    folder = root / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "desktop.log", maxBytes=500_000,
                                                   backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def _own_taskbar_icon() -> None:
    """Окно запускает pythonw.exe: без своего имени на панели задач был бы значок Python."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError) as exc:
        LOG.debug("Свой значок на панели задач не включился: %s", exc)
