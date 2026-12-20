"""Точка входа: login / run / once / probe / check."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .browser import cdp_version, find_chrome, launch_chrome
from .config import Config, load_env_file
from .errors import (ConfigError, ManualInterventionRequired, NotifierError,
                     SessionExpired, TelegramError)
from .fetcher import lane_from_url
from .search_config import LaneKeys
from .launcher import app_root, start
from .logs import setup_logging
from .probe import probe
from .runner import EXIT_MANUAL_ACTION, poll_once, run_forever
from .search_config import Sites, read_find_loads_url, read_sources_raw, save_lanes
from .session import (attached_session, browser_session, export_storage_state,
                      login, save_storage_state)
from .telegram import TelegramNotifier

LOG = logging.getLogger("navisphere")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="navisphere",
        description="Мониторинг Find Loads на Navisphere Carrier с уведомлениями в Telegram",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    login_cmd = sub.add_parser(
        "login", help="Интерактивный вход (видимое окно), сохраняет storage_state.json"
    )
    login_cmd.add_argument("--headful", action="store_true",
                           help="Показать окно браузера (то же, что HEADFUL=1)")
    sub.add_parser("check", help="Проверить конфиг и отправить тестовое сообщение в Telegram")
    sub.add_parser("chatid", help="Показать chat_id чатов, где бот видел сообщения")

    browser_cmd = sub.add_parser(
        "browser",
        help="Открыть Chrome, в котором будет работать бот (вход и фильтры — вашими руками)",
    )
    browser_cmd.add_argument("--url", default="", help="Что открыть (по умолчанию портал)")

    sub.add_parser(
        "export-session",
        help="Выгрузить сессию из открытого Chrome в storage_state.json (для сервера)",
    )
    sub.add_parser(
        "lanes",
        help="Записать открытые вкладки Find Loads как лейны в search.json",
    )

    sub.add_parser(
        "start",
        help="Всё сразу: проверить настройки, открыть браузер, дождаться вкладок, опрашивать",
    )

    once = sub.add_parser("once", help="Один цикл опроса")
    once.add_argument("--dry-run", action="store_true",
                      help="Ничего не слать и не писать в стор — только показать результат")
    once.add_argument("--seed", action="store_true",
                      help="Запомнить текущую выдачу как виденную, ничего не отправляя")

    sub.add_parser("run", help="Бесконечный цикл опроса (режим сервиса)")

    probe_cmd = sub.add_parser("probe", help="Снять структуру страницы и сетевых запросов")
    probe_cmd.add_argument("url", nargs="?", default="",
                           help="URL страницы поиска (по умолчанию find_loads_url из search.json)")
    probe_cmd.add_argument("--headful", action="store_true",
                           help="Показать окно, чтобы задать фильтры руками")
    probe_cmd.add_argument("--out", default="probe", help="Каталог для отчётов")
    probe_cmd.add_argument("--wait", type=int, default=120,
                           help="Сколько секунд слушать вкладку (по умолчанию 120)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = app_root()
    load_env_file(root)

    try:
        config = Config.load(root)
    except ConfigError as exc:
        setup_logging("INFO")
        LOG.error("Ошибка конфигурации: %s", exc)
        return EXIT_CONFIG

    setup_logging(config.log_level)
    notifier = TelegramNotifier(token=config.telegram_token, chat_id=config.telegram_chat_id)

    try:
        return _dispatch(args, config, notifier)
    except ConfigError as exc:
        LOG.error("Ошибка конфигурации: %s", exc)
        return EXIT_CONFIG
    except (ManualInterventionRequired, SessionExpired) as exc:
        LOG.error("Нужно вмешательство человека: %s", exc)
        return EXIT_MANUAL_ACTION
    except NotifierError as exc:
        LOG.error("Ошибка: %s", exc)
        return EXIT_ERROR
    except KeyboardInterrupt:
        LOG.info("Прервано пользователем")
        return EXIT_OK


def _dispatch(args, config: Config, notifier: TelegramNotifier) -> int:
    if args.command == "login":
        return _cmd_login(config, headful=args.headful or config.headful)
    if args.command == "check":
        return _cmd_check(config, notifier)
    if args.command == "chatid":
        return _cmd_chatid(notifier)
    if args.command == "browser":
        return _cmd_browser(config, args.url)
    if args.command == "start":
        return start()
    if args.command == "export-session":
        return _cmd_export_session(config)
    if args.command == "lanes":
        return _cmd_lanes(config)
    if args.command == "probe":
        # probe запускают на ещё не заполненном search.json — валидация тут не нужна.
        search_url = args.url or read_find_loads_url(config.search_config_path)
        if config.attached:
            probe(config, search_url, out_dir=Path(args.out), headful=True,
                  wait_seconds=args.wait)
            return EXIT_OK
        if not search_url:
            search_url = config.login_url
            LOG.info(
                "find_loads_url ещё не заполнен — открываю %s. Перейдите в Find Loads "
                "и задайте фильтры руками, запросы запишутся.", search_url,
            )
        probe(config, search_url, out_dir=Path(args.out),
              headful=args.headful or config.headful, wait_seconds=args.wait)
        return EXIT_OK

    sites = Sites.load(config.search_config_path)
    if args.command == "once":
        result = poll_once(config, sites, notifier, dry_run=args.dry_run, seed=args.seed)
        LOG.info("Всего %s, новых %s, отправлено %s%s",
                 result.total, result.new, result.sent,
                 " (dry-run)" if args.dry_run else "")
        return EXIT_OK
    if args.command == "run":
        return run_forever(config, sites, notifier)

    raise ConfigError(f"Неизвестная команда: {args.command}")


def _cmd_login(config: Config, *, headful: bool) -> int:
    config.require_credentials()
    if not headful:
        LOG.warning(
            "HEADFUL не включён. Если Okta спросит второй фактор или капчу, пройти их "
            "будет невозможно. Рекомендуется: python -m navisphere login --headful"
        )
    with browser_session(config, headful=headful, use_storage_state=False) as (
        _browser, context, page,
    ):
        login(page, config, interactive=headful)
        save_storage_state(context, config.storage_state_path)
    LOG.info("Готово. Дальше можно запускать `python -m navisphere once`.")
    return EXIT_OK


def _cmd_export_session(config: Config) -> int:
    """Снимает cookies с браузера пользователя — сервер въедет по ним без Okta."""
    cookies = export_storage_state(config, config.storage_state_path)
    LOG.info("Сессия сохранена: %s (%s cookies)", config.storage_state_path, cookies)
    LOG.info(
        "Скопируйте этот файл на сервер. Пароль туда не едет — только сессия, "
        "и она однажды протухнет: бот тогда напишет в Telegram."
    )
    return EXIT_OK


def _cmd_lanes(config: Config) -> int:
    """Переносит открытые вкладки в search.json — каждому сайту свои."""
    raw_sources = read_sources_raw(config.search_config_path)
    if not raw_sources:
        LOG.error("Не удалось прочитать %s", config.search_config_path)
        return EXIT_CONFIG

    with attached_session(config) as (_context, pages):
        urls = [page.url for page in pages if page.url]

    total = 0
    for source in raw_sources:
        slug = str(source.get("slug") or "")
        name = str(source.get("name") or slug or "источник")
        url_match = str(source.get("url_match") or "")
        results_match = str(source.get("results_match") or config.results_url_match)
        keys = LaneKeys.parse(source.get("lane_keys") or {})

        mine = [url for url in urls
                if (not url_match or url_match in url)
                and (not results_match or results_match in url)]
        if not mine:
            LOG.info("%s: открытых вкладок с выдачей нет — лейны не трогаю", name)
            continue

        lanes = []
        for index, url in enumerate(mine, start=1):
            lane = lane_from_url(url, fallback=f"Лейн {index}", keys=keys)
            lanes.append({"name": lane.name, "url": lane.url})
            LOG.info("%s: лейн %s — %s", name, index, lane.name)

        save_lanes(config.search_config_path, lanes, slug)
        total += len(lanes)

    if not total:
        LOG.error("Нет открытых вкладок с выдачей — записывать нечего")
        return EXIT_CONFIG

    LOG.info("Записано лейнов: %s", total)
    return EXIT_OK


def _cmd_browser(config: Config, url: str) -> int:
    """Открывает Chrome с отладочным портом — к нему и будет подключаться бот."""
    target = url or config.login_url
    running = cdp_version(config.cdp_port)
    if running:
        LOG.info(
            "Chrome с отладочным портом %s уже открыт (%s) — используйте его.",
            config.cdp_port, running.get("Browser", "?"),
        )
        return EXIT_OK

    launch_chrome(find_chrome(config.chrome_path), config.chrome_profile_dir,
                  config.cdp_port, target)
    LOG.info(
        "Chrome открыт с отдельным профилем %s. Войдите в Navisphere, откройте "
        "Find Loads, задайте фильтры и оставьте вкладку открытой. Вход в этом "
        "профиле сохранится — повторно логиниться не придётся.",
        config.chrome_profile_dir,
    )
    LOG.info("Дальше: python -m navisphere probe   (снимет структуру выдачи)")
    return EXIT_OK


def _cmd_chatid(notifier: TelegramNotifier) -> int:
    chats = notifier.discover_chats()
    if not chats:
        LOG.warning(
            "Апдейтов нет. Напишите боту любое сообщение (или добавьте его в группу "
            "и напишите там) и запустите команду снова."
        )
        return EXIT_OK
    for chat in chats:
        LOG.info("chat_id=%s  type=%s  %s", chat["chat_id"], chat["type"], chat["title"])
    LOG.info("Подставьте нужный chat_id в TELEGRAM_CHAT_ID в .env")
    return EXIT_OK


def _cmd_check(config: Config, notifier: TelegramNotifier) -> int:
    LOG.info("режим браузера: %s", config.browser_mode)
    if config.attached:
        running = cdp_version(config.cdp_port)
        LOG.info(
            "Chrome на порту %s: %s", config.cdp_port,
            running.get("Browser", "подключён") if running
            else "НЕ найден — откройте `python -m navisphere browser`",
        )
    else:
        LOG.info("storage_state: %s (%s)", config.storage_state_path,
                 "есть" if config.storage_state_path.exists() else "НЕТ — нужен login")
    LOG.info("интервал опроса: %sс (+ джиттер до %sс)",
             config.poll_interval_seconds, config.poll_jitter_seconds)
    try:
        sites = Sites.load(config.search_config_path)
        for source in sites.sources:
            LOG.info("источник %s: режим %s, лейнов %s",
                     source.name or source.slug, source.mode, len(source.lanes))
            for lane in source.lanes:
                LOG.info("  лейн: %s", lane.name)
    except ConfigError as exc:
        LOG.warning("search.json пока не готов: %s", exc)

    try:
        notifier.send("🔧 Проверка связи: бот Navisphere настроен и может писать в этот чат.")
    except TelegramError as exc:
        if "chat not found" in str(exc):
            LOG.error(
                "Telegram не знает чат %s. Напишите новому боту любое сообщение "
                "(в личке — нажмите Start), затем `python -m navisphere chatid` "
                "и подставьте показанный chat_id в .env.", config.telegram_chat_id,
            )
            return EXIT_CONFIG
        raise

    LOG.info("Тестовое сообщение отправлено в чат %s", config.telegram_chat_id)
    return EXIT_OK
