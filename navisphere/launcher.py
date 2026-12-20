"""Пошаговый запуск «в одно действие»: проверить всё, объяснить, запустить.

Отдельно от cli.py, потому что задача другая: cli — набор точных команд для
человека, знающего проект, launcher — один сценарий для двойного клика по exe.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .browser import cdp_version, find_chrome, launch_chrome, list_tabs, open_tab
from .config import Config, load_env_file
from .errors import ConfigError, TelegramError
from . import embedded, journal
from .logs import setup_logging
from .runner import EXIT_MANUAL_ACTION, run_forever
from .search_config import Sites
from .setup_wizard import FirstRun
from .install_home import app_home, move_in, previous, remember
from . import guard, single_bot
from .telegram import TelegramNotifier

TOTAL_STEPS = 5
CHROME_BOOT_SECONDS = 30

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Step:
    """Результат шага проверки: что показать человеку и можно ли идти дальше."""

    ok: bool
    message: str
    hint: str = ""


def say(text: str = "", end: str = "\n") -> None:
    """Печатает строку, не спотыкаясь об узкую кодировку консоли Windows."""
    stream = sys.stdout
    if stream is None:          # программа с окном: консоли нет
        LOG.info("%s", text)
        return
    try:
        stream.write(text + end)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", "ascii") or "ascii"
        stream.write(text.encode(encoding, "replace").decode(encoding) + end)
    stream.flush()


def ask(prompt: str) -> str:
    """Вопрос в окне exe. Закрытый ввод (запуск без консоли) — пустой ответ."""
    say(prompt, end="")
    try:
        return input()
    except (EOFError, KeyboardInterrupt, RuntimeError):
        return ""


def every(seconds: int) -> str:
    """«раз в 50 сек» или «раз в 5 мин» — без «раз в 0 мин» для коротких интервалов."""
    if seconds < 120:
        return f"раз в {seconds} сек"
    return f"раз в {round(seconds / 60)} мин"


def step(number: int, title: str) -> None:
    say(f"[{number}/{TOTAL_STEPS}] {title}")


def app_root() -> Path:
    """Папка с .env, search.json и файлами состояния (`install_home.app_home`)."""
    return app_home()


# --------------------------------------------------------------------- проверки


def check_config(root: Path, *, wizard=None) -> tuple[Config | None, Step]:
    """Читает .env. На новом компьютере его нет — тогда настраивает Telegram диалогом."""
    if not (root / ".env").exists() and wizard is None:
        old = previous(root)
        if old is not None:
            moved = move_in(old, root)
            say(f"Перенёс настройки из прошлой папки бота ({old}): {', '.join(moved)}. "
                "Браузер бота — прежний, входы на биржи те же.")
    if not (root / ".env").exists():
        helper = wizard if wizard is not None else FirstRun(ask=ask, say=say)
        if helper.write(root) is None:
            return None, Step(
                ok=False,
                message="Telegram не настроен",
                hint="Запустите exe заново, когда под рукой будет токен бота от @BotFather.",
            )
    if not load_env_file(root):
        return None, Step(ok=False, message="файл .env не прочитан",
                          hint=f"Проверьте файл .env в папке {root}.")
    try:
        config = Config.load(root)
    except ConfigError as exc:
        return None, Step(ok=False, message="настройки неполные", hint=str(exc))
    remember(root, config.chrome_profile_dir)
    return config, Step(ok=True, message=f"режим {config.browser_mode}, опрос "
                                         f"{every(config.poll_interval_seconds)}")


def check_telegram(notifier: TelegramNotifier, chat_id: str) -> Step:
    restarted = os.environ.get(guard.RESTARTED_ENV, "")
    text = (f"🔄 Бот Navisphere перезапустился после сбоя ({restarted}) — работаю дальше."
            if restarted else "🔧 Бот Navisphere запускается.")
    try:
        notifier.send(text)
    except TelegramError as exc:
        if "chat not found" in str(exc):
            return Step(
                ok=False,
                message="Telegram не знает этот чат",
                hint="Откройте бота в Telegram и нажмите Start. Если чат другой — "
                     "удалите файл .env и запустите exe заново: бот найдёт чат сам.",
            )
        return Step(ok=False, message="Telegram не отвечает", hint=str(exc))
    return Step(ok=True, message=f"сообщение ушло в чат {chat_id}")


def check_search(config: Config) -> Step:
    try:
        sites = Sites.load(config.search_config_path)
    except ConfigError as exc:
        return Step(ok=False, message="search.json не готов", hint=str(exc))

    parts = [f"{source.name or source.slug or 'источник'}: {len(source.lanes)} лейн(ов)"
             for source in sites.sources]
    return Step(ok=True, message="; ".join(parts))


def ensure_browser(config: Config) -> Step:
    """Если Chrome с отладочным портом не открыт — открывает его."""
    running = cdp_version(config.cdp_port)
    if running:
        return Step(ok=True, message=f"уже открыт ({running.get('Browser', '?')})")
    if embedded.active():
        return _wait_for_app_browser(config)

    try:
        chrome = find_chrome(config.chrome_path)
    except ConfigError as exc:
        return Step(ok=False, message="Chrome не найден", hint=str(exc))

    launch_chrome(chrome, config.chrome_profile_dir, config.cdp_port, config.login_url)
    deadline = time.monotonic() + CHROME_BOOT_SECONDS
    while time.monotonic() < deadline:
        if cdp_version(config.cdp_port):
            return Step(ok=True, message="открыт")
        time.sleep(1)
    return Step(
        ok=False,
        message="Chrome не отозвался",
        hint=f"Порт {config.cdp_port} занят другим процессом? "
             "Закройте лишние окна Chrome и запустите заново.",
    )


def _wait_for_app_browser(config: Config) -> Step:
    """Браузер открывает окно программы — движок только ждёт его порт."""
    deadline = time.monotonic() + CHROME_BOOT_SECONDS
    while time.monotonic() < deadline:
        if cdp_version(config.cdp_port):
            return Step(ok=True, message="браузер программы готов")
        time.sleep(1)
    return Step(ok=False, message="браузер программы не отозвался",
                hint=f"Порт {config.cdp_port} не открылся. Перезапустите программу.")


def open_board_tabs(config: Config, sites: Sites, *, tabs=list_tabs,
                    open_url=open_tab) -> list[str]:
    """Открывает каждую биржу, у которой в Chrome нет ни одной вкладки.

    На новом компьютере так человек сразу видит все сайты и входит в них по
    очереди. Вкладки открывает сам браузер — они переживут отключение бота.
    """
    urls = [str(item.get("url") or "") for item in tabs(config.cdp_port)]
    opened = []
    for source in sites.sources:
        if not (source.enabled and source.find_loads_url and source.url_match):
            continue
        marks = [mark for mark in (source.url_match, source.login.page_match) if mark]
        if any(mark in url for mark in marks for url in urls):
            continue
        if open_url(config.cdp_port, source.find_loads_url):
            opened.append(source.name or source.slug)
    return opened


# --------------------------------------------------------------------- сценарий


def start(root: Path | None = None, *, wizard=None) -> int:
    """Полный запуск: проверки → сайты бирж в Chrome → бесконечный опрос."""
    base = root or app_root()
    if embedded.active():
        embedded.watch_parent()

    say("=" * 58)
    say("  Navisphere Carrier → Telegram")
    say("=" * 58)
    say(f"  папка: {base}")
    say()

    step(1, "Проверяю настройки...")
    config, result = check_config(base, wizard=wizard)
    if not result.ok or config is None:
        return _fail(result)
    say(f"      OK: {result.message}")
    setup_logging(config.log_level, compact=True)
    journal.attach(base / "logs")
    # До Telegram: вторая копия не должна ни писать в чат, ни искать грузы.
    claim = single_bot.claim(config.telegram_token)
    if claim is None:
        say(f"      ОШИБКА: {single_bot.BUSY_TEXT}")
        return guard.EXIT_BUSY
    try:
        return _checked_run(base, config)
    finally:
        claim.release()


def _checked_run(base: Path, config: Config) -> int:
    """Шаги 2–5 и опрос: замок одной копии уже взят."""
    step(2, "Проверяю search.json...")
    result = check_search(config)
    if not result.ok:
        return _fail(result)
    say(f"      OK: {result.message}")

    step(3, "Проверяю Telegram...")
    notifier = TelegramNotifier(token=config.telegram_token, chat_id=config.telegram_chat_id)
    result = check_telegram(notifier, config.telegram_chat_id)
    if not result.ok:
        return _fail(result, retry=True)
    say(f"      OK: {result.message}")

    step(4, "Проверяю браузер...")
    result = ensure_browser(config)
    if not result.ok:
        return _fail(result, retry=True)
    say(f"      OK: {result.message}")

    sites = Sites.load(config.search_config_path)
    opened = open_board_tabs(config, sites)
    if opened:
        say(f"      Открыл сайты: {', '.join(opened)}.")
        say("      Войдите в них в этом окне Chrome — вход запомнится.")
    say("      Попросит сайт код — бот напишет в Telegram, ответьте ему кодом.")

    step(5, f"Запускаю опрос {every(config.poll_interval_seconds)}.")
    say("      Новые грузы будут приходить в Telegram.")
    say("      Ctrl+C — остановить. Окно можно свернуть.")
    say()
    return run_forever(config, sites, notifier)


def _fail(result: Step, *, retry: bool = False) -> int:
    """Шаг не прошёл. Сеть и браузер — дело временное: сторож попробует снова."""
    say(f"      ОШИБКА: {result.message}")
    if result.hint:
        for line in result.hint.splitlines():
            say(f"      {line}")
    return 1 if retry else guard.EXIT_SETUP


def main() -> int:
    """Точка входа exe: сторож, который держит бота запущенным (`guard.py`).

    Сам бот работает рабочим процессом (`--worker`). Окно не закрывается, пока
    человек не прочитает итог.
    """
    if guard.enabled():
        code = guard.supervise(say=say)
    else:
        code = _work()
        if guard.is_worker():
            return code              # итог покажет сторож
    if code not in (0, guard.STATUS_CONTROL_C_EXIT):
        say()
        _pause()
    return code


def _work() -> int:
    """Один запуск бота. Коды — для сторожа: что перезапускать, а что нет."""
    try:
        code = start()
    except KeyboardInterrupt:
        say("\nОстановлено.")
        return guard.EXIT_OK
    except Exception as exc:  # noqa: BLE001 — иначе окно exe закроется без объяснений
        say(f"\nНеожиданная ошибка: {exc}")
        return 1
    if code == EXIT_MANUAL_ACTION:
        return guard.EXIT_MANUAL
    return code


def _pause() -> None:
    try:
        input("Нажмите Enter, чтобы закрыть окно...")
    except (EOFError, KeyboardInterrupt):
        pass
