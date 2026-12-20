"""Цикл опроса: получить грузы, отсеять уже виденные, отправить новые."""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from dataclasses import dataclass, field, replace

from .alerts import AlertThrottle, send_alert
from .config import Config
from .details import AuthCapture, enrich, first_value
from . import autologin, embedded, journal
from .cards import CACHE as CARDS, fill_in
from .doctor import BrowserDoctor
from .watchdog import CycleWatchdog
from .emptiness import EmptyWatch, silence_message
from .errors import (BrowserStuck, BrowserUnavailable, ConfigError, FetchError,
                     ManualInterventionRequired, NotifierError, RateLimited,
                     SessionExpired, SignInNeeded)
from .inbox import Inbox
from .menu import COMMANDS as MENU_COMMANDS, BotCommands, ChatListener
from .arrive import fetch_arrive_loads
from .chapi import fetch_ch_loads
from .echo import PRICE_URL as ECHO_PRICE_URL, carrier_of, fetch_echo_loads
from .emerge import fetch_emerge_loads
from .distance import keep_near_lane
from .fetcher import fetch_loads, lane_from_url, lane_signature
from .first_look import first_look
from .quiet import digest as morning_digest, forget as forget_digest
from .status_watch import StatusWatch
from .notify_settings import NotifySettings, read_settings as read_notify
from .lane_trouble import LaneTrouble
from .lane_stats import LaneStats
from .search_watch import SearchWatch
from .board_reads import BoardReads
from .quiet import hold as hold_for_night
from .quiet import keep as keep_for_morning, mode_now as quiet_mode_now
from .rules import QUIET_SILENT
from .frontdoor import DoorKeeper, FrontDoor, script_name
from .vercel_site import VercelSite
from .webui import PAGE
from .login_ahead import renew_ahead, renewing
from .loads import DEADHEAD_IN_TEXT, Load, clean, kind_change_note
from .loads_feed import FEED_NAME, add as add_to_feed, entry_of as feed_entry
from .loads_feed import read as read_feed
from .gchat import VIA_BOT_BROWSER, ChromeChat, GChatPoster
from .gchat import CHANNEL_NAMES, CHANNELS, brokers as gchat_brokers, chat_key
from .gchat import read_settings as gchat_settings, set_autosend, update as update_gchat
from .gchat_extension import write_extension
from .gchat_keeper import STATE_NAME as GCHAT_STATE_NAME, ChatKeeper
from .gchat_relay import ExtensionRelay, relay_key
from .message import buttons, format_message
from .graphql import GraphQL, get_json, post_json
from .headers import (cached_headers, cached_side_headers, forget_headers, headers_for_site,
                      login_expired, side_headers, site_page)
from .route_cycle import with_new_routes
from .routes import has_fresh
from .search_config import MODE_GRAPHQL, Lane, SearchConfig, Sites
from .memory import advice as memory_advice, is_low_memory
from .pacer import PACER
from .presence import PRESENCE, away_text
from .pause import expired, is_paused, resume
from .seen_store import SeenStore
from .attention import ATTENTION
from .signin import DESK as CODES, enter_waiting_code, help_sign_in
from .signin import forget as forget_sign_in
from .status import save_menu, save_status
from .webapi import Api
from .webserver import MenuServer, stored_key
from .setup_steps import apply as apply_setup
from .tabs import keep_lane_tabs, keep_url_tabs
from .browser import close_tab, list_tabs, open_tab, site_tab_ids
from .session import drop_driver, ensure_lane_tabs, ensure_session, open_session
from .telegram import SEND_PAUSE_SECONDS, TelegramNotifier, escape
from .tunnel import TunnelKeeper, available as tunnel_available, stop_strays
from .uber import fetch_uber_loads, page_post, uber_carrier
from .uber_tab import page_post_many

LOG = logging.getLogger(__name__)

ALERT_RELOGIN = "relogin_required"
ALERT_FETCH = "fetch_failures"
ALERT_EMPTY = "empty_results"
# Источник читается, но раз за разом отдаёт пусто — обычно это поломка.
ALERT_SILENT = "source_silent"
# На компьютере кончилась память — объяснение, а не отчёт о сбое.
ALERT_MEMORY = "low_memory"
MAX_CONSECUTIVE_FAILURES = 3
# Пустая выдача сама по себе нормальна, но если она держится час с лишним —
# скорее всего сломались селекторы или страница отдаёт не то, что мы ждём.
MAX_CONSECUTIVE_EMPTY_POLLS = 12
# Как часто бот заглядывает в чат во время паузы между циклами.
CHAT_POLL_SECONDS = 2.0
# Сколько дать странице отрисоваться, прежде чем настраивать фильтры.
TAB_SETTLE_MS = 6_000
EXIT_MANUAL_ACTION = 3


@dataclass(frozen=True)
class PollResult:
    total: int
    new: int
    sent: int
    seeded: bool
    changed: int = 0
    # Источники, которые в этом цикле прочитать не удалось.
    failed: tuple[str, ...] = ()
    # Сколько грузов дал каждый источник: по нулям видно, что сайт замолчал.
    by_source: Mapping[str, int] = field(default_factory=dict)
    # Почему не прочитался каждый из `failed` — это уходит в сообщение о сбое.
    reasons: Mapping[str, str] = field(default_factory=dict)
    # Не читались, но и не падали (ждут своего интервала, ещё читаются в фоне).
    idle: tuple[str, ...] = ()


def select_new(loads: list[Load], store: SeenStore) -> list[Load]:
    """Грузы, которых ещё не показывали. Порядок сохраняется, дубли схлопываются.

    Груз считается знакомым и по номеру, и по сути: биржи снимают объявление и
    выкладывают заново с новым номером, а работа за ним стоит та же.
    """
    seen_in_batch: set[str] = set()
    fresh = []
    for load in loads:
        names = load.keys()
        if any(name in store or name in seen_in_batch for name in names):
            continue
        seen_in_batch.update(names)
        fresh.append(load)
    return fresh


def sources_of(sites) -> tuple[SearchConfig, ...]:
    """Терпим и контейнер источников, и одиночный источник (старые вызовы)."""
    return tuple(getattr(sites, "sources", None) or (sites,))


def select_changed(loads: list[Load], store: SeenStore) -> list[tuple[Load, str]]:
    """Грузы, которые уже показывали, но у них сменился тип брони.

    Главный случай: у C.H. Robinson груз был «Online only», стал «Contact CHR» —
    это по сути новая возможность, и о ней надо сказать.
    """
    changed = []
    seen_in_batch: set[str] = set()
    for load in loads:
        key = load.key
        if key in seen_in_batch or key not in store or not load.kind:
            continue
        was = store.kind_of(key)
        if was and was != load.kind:
            seen_in_batch.add(key)
            changed.append((load, was))
    return changed


def poll_once(
    config: Config,
    sites,
    notifier: TelegramNotifier,
    *,
    dry_run: bool = False,
    seed: bool = False,
    kinds: frozenset[str] | None = None,
) -> PollResult:
    """Один цикл опроса по всем источникам.

    Источники независимы: упавший сайт не мешает остальным. Цикл считается
    проваленным, только если легли все. Грузы биржи уходят в чат, как только она
    прочиталась: CH не ждёт Uber, Uber не ждёт Arrive.

    :param seed: записать текущую выдачу как виденную, ничего не отправляя —
        так добавляют новый источник, чтобы он не вывалил всё разом.
    :param kinds: режим отправки; None — взять из .env. К источникам, которые не
        различают способ брони (Uber), не применяется.
    """
    wanted = kinds if kinds is not None else config.send_kinds
    store = _store_now(config)
    first_run = store.is_empty()
    seeded = seed or (first_run and not config.notify_on_first_run)
    rules = getattr(sites, "rules", None)
    if not (dry_run or seeded):
        _morning_news(config, rules, notifier)

    try:
        return _poll_boards(config, sites, notifier, store=store, wanted=wanted,
                            seeded=seeded, dry_run=dry_run, seed=seed)
    except BaseException:
        _take_tally()                  # оборванный цикл: его счёт следующему не нужен
        raise


def _poll_boards(config: Config, sites, notifier, *, store: SeenStore,
                 wanted: frozenset[str], seeded: bool, dry_run: bool,
                 seed: bool) -> PollResult:
    """Чтение всех бирж; грузы каждой уходят, как только она прочиталась."""
    rules = getattr(sites, "rules", None)
    sources = sources_of(sites)
    auths = {source.slug: _AUTHS.setdefault(source.slug, AuthCapture(source.detail.auth_host))
             for source in sources}
    failed: list[str] = []
    reasons: list[str] = []
    why: dict[str, str] = {}
    counts: dict[str, int] = {}
    # Биржи, которые в этом цикле не читались, но и не падали: ждут своего интервала.
    waited: set[str] = set()

    with open_session(config) as (context, pages):
        warn_about_sleeping_tabs(pages)
        sources, new_routes = with_new_routes(config, context, sources, notifier)
        current = frozenset(source.name or source.slug for source in sources)
        _remember_latest(sources)
        post = _Post(config=config, notifier=notifier, rules=rules, names=current,
                     new_routes=tuple(new_routes), send=not seeded, count_only=dry_run)
        # Вместе разбираем, только когда нужен взгляд на всю выдачу сразу: первый
        # запуск, только что добавленный маршрут, пробный прогон.
        alone = not (dry_run or new_routes or (seeded and not seed))
        _set_post(post if alone else None)
        held: list[_Batch] = []

        def enrich(fresh: list[Load]) -> list[Load]:
            # Карточки тянем только для новых — их единицы, и соединение ещё живо.
            return _enrich_by_source(context, fresh, sources, auths)

        def hand_over(source: SearchConfig, found: list[Load], broken=frozenset(),
                      found_at: float | None = None) -> None:
            name = source.name or source.slug
            counts[name] = len(found)
            _LAST_COUNTS[name] = len(found)
            LANE_STATS.note(name, found, broken=broken)
            _watch_lanes(source, broken)
            READS.read(name)
            _signed_in(config, source)
            batch = _Batch(source=source, loads=tuple(found), broken=frozenset(broken),
                           found_at=found_at or time.monotonic())
            if alone:
                _deliver(post, [batch], enrich)
            else:
                # Два чтения одной биржи за цикл — в общий разбор идёт последнее.
                held[:] = [item for item in held if item.source.slug != source.slug] + [batch]

        def refused(source: SearchConfig, exc: Exception) -> None:
            # Сайт просит войти: просим код в чате и идём дальше — введём, когда придёт.
            name = source.name or source.slug
            LOG.error("Источник «%s» не пускает: %s", name, exc)
            help_sign_in(config, pages, source, notifier)
            failed.append(name)
            reasons.append(f"{name}: {str(exc).splitlines()[0][:200]}")
            why[name] = str(exc).splitlines()[0][:200]

        def resting(source: SearchConfig) -> bool:
            """Биржа отдыхает после 429/503 или ещё не пора — в этом цикле её не трогаем."""
            name = source.name or source.slug
            left = PACER.resting(source.slug)
            if left:
                # Отдых после 429/503 — это сбой, о нём говорим (его темп тоже стал реже).
                seconds = max(1, math.ceil(left))
                failed.append(name)
                reasons.append(f"{name}: отдыхает после 429/503, ещё {seconds} с")
                why[name] = f"сайт просил реже или перегружен — пауза ещё {seconds} с"
                return True
            if not PACER.due(source.slug, _every(source)):
                # Ещё не пора по темпу биржи — не сбой: прошлый счёт оставляем, чтобы не «молчала».
                counts[name] = _LAST_COUNTS.get(name, 0)
                waited.add(name)
                return True
            PACER.started(source.slug)
            return False

        def broke(source: SearchConfig, exc: Exception) -> None:
            name = source.name or source.slug
            reason = str(exc).splitlines()[0][:200]
            if isinstance(exc, RateLimited):
                # Биржа просит реже — она отдыхает, остальные читаются дальше.
                reason += f" — даю ей отдохнуть {PACER.slowed(source.slug)} с"
            failed.append(name)
            reasons.append(f"{name}: {reason}")
            why[name] = reason
            LOG.error("Источник «%s» не прочитан: %s", name, reason)

        def collect(name: str, reading: _Reading) -> None:
            """Чтение, которое разбирает сам цикл: протух вход, все направления упали,
            биржа дочиталась, когда разбирать в фоне было нельзя."""
            source = reading.source
            if name not in current:
                return                      # биржу убрали из настроек, пока она читалась
            if reading.overdue:
                broke(source, FetchError(f"не ответила за {INFLIGHT_LIMIT_SECONDS} с"))
                return
            broken: set[str] = set()
            try:
                found = _result_or_retry(context, source, reading.futures, store, broken)
            except SessionExpired as exc:
                refused(source, exc)
                return
            except Exception as exc:  # noqa: BLE001 — сайт упал, остальные работают
                broke(source, exc)
                return
            PACER.fine(source.slug)
            _log_took(source, {name: reading.started}, reading.finished)
            hand_over(source, [replace(load, source=source.slug, source_name=source.name)
                               for load in found], broken, found_at=reading.finished)
            # Цикл успел забрать чтение раньше фонового потока — дальше биржа идёт сама.
            _chain_next(name, reading)

        # Вход вот-вот кончится — вкладка идёт за новым, а читаем пока со старым: ждать её некому.
        renew_ahead(context, [source for source in sources if _reads_aside(source)])
        # Биржи, читаемые запросом, идут одновременно в общих потоках: браузер им
        # нужен только чтобы взять вход. Дочиталась — её грузы разбираются и уходят
        # тут же, в потоке чтения (`_hand_over_aside`). Остальное (Uber, разметка) —
        # здесь, пока запросы в пути. Медленную биржу цикл не ждёт: она дочитывается
        # в фоне и отправляет своё сама.
        pool = _board_pool()
        cycle_started = time.monotonic()
        started_now: list[SearchConfig] = []
        clock: dict[str, float] = {}
        for source in sources:
            name = source.name or source.slug
            try:
                # Код из чата, если он пришёл, — сначала во вкладку входа.
                if enter_waiting_code(pages, source, notifier):
                    forget_headers(source.slug)
                if not _reads_aside(source):
                    continue
                done = _take_done(name)
            except SessionExpired as exc:
                refused(source, exc)
                continue
            except Exception as exc:  # noqa: BLE001 — сайт упал, остальные работают
                broke(source, exc)
                continue
            if done is not None:
                # Дочиталась между циклами, а в фоне не разобрали (протух вход, разбор
                # был нельзя) — сразу, до нового чтения: старое не придёт позже свежего.
                collect(name, done)
                if name in why:
                    continue                # не прочиталась — снова в следующем цикле
            elif _is_reading(name):
                # Ещё читается с прошлого цикла — прошлый счёт, а не «ноль грузов».
                counts[name] = _LAST_COUNTS.get(name, 0)
                continue
            try:
                if resting(source):
                    continue
                headers = headers_for_site(context, source)
                side = side_headers(context, source)
                needs = _needs_detail(source, store)
                with _INFLIGHT_LOCK:
                    if name in _INFLIGHT:
                        # Только что запустилась сама (`_start_chained`) — второе чтение ни к чему.
                        counts[name] = _LAST_COUNTS.get(name, 0)
                        continue
                    reading = _Reading(source=source, started=time.monotonic())
                    parts = _by_lane(source)
                    reading.futures = [pool.submit(_api_work(part, headers, needs, side=side))
                                       for part in parts]
                    _INFLIGHT[name] = reading
                _follow(reading, parts)
                started_now.append(source)
            except SessionExpired as exc:
                refused(source, exc)
            except Exception as exc:  # noqa: BLE001 — сайт упал, остальные работают
                broke(source, exc)

        for source in sources:
            if _reads_aside(source) or resting(source):
                continue
            broken: set[str] = set()
            try:
                clock[source.name or source.slug] = time.monotonic()
                found = _read_source(config, context, pages, source, auths[source.slug],
                                     wanted, store, broken=broken)
                PACER.fine(source.slug)
                _log_took(source, clock)
            except SessionExpired as exc:
                refused(source, exc)
                continue
            except Exception as exc:  # noqa: BLE001 — сайт упал, остальные работают
                broke(source, exc)
                continue
            hand_over(source, found, broken)

        for source in started_now:
            _keep_tabs_quietly(config, context, source)
        _back_from_login(context, sources, reads=READS.snapshot(),
                         down=set(why) | set(SEARCH_WATCH.snapshot()["boards"]))

        for name, reading in _ready_readings(cycle_started):
            collect(name, reading)

        if failed and len(failed) == len(sources):
            # Легли все — это уже не частный сбой, а общая проблема.
            # Причины важнее списка имён: по ним видно, что чинить.
            raise FetchError("ни один источник не прочитан. " + "; ".join(reasons))
        if held:
            _deliver(post, held, enrich)

    # Биржи, дочитанные в фоне, допишут свои уведомления — тогда и подводим итог.
    _DELIVERIES.wait(DELIVERY_WAIT_SECONDS)
    trouble = _take_aside_error()
    if trouble is not None:
        # Telegram не принял грузы из фона — это сбой цикла: пауза, отчёт, как раньше.
        raise trouble
    tally = _take_tally()
    names = [source.name or source.slug for source in sources]
    by_source = {name: counts.get(name, 0 if name in why else _LAST_COUNTS.get(name, 0))
                 for name in names}
    # Не прочитаны, но и не упали: ждут своего интервала или ещё читаются в фоне.
    idle = tuple(name for name in names
                 if name not in why and (name in waited or _is_reading(name)))
    return _summary(tally, seeded=seeded, dry_run=dry_run, seed=seed, notifier=notifier,
                    failed=tuple(failed), by_source=by_source, reasons=why, idle=idle)


def _summary(tally: _Tally, *, seeded: bool, dry_run: bool, seed: bool, notifier,
             failed: tuple[str, ...], by_source: dict[str, int],
             reasons: dict[str, str], idle: tuple[str, ...] = ()) -> PollResult:
    """Итог цикла по счёту разборов."""
    result = PollResult(total=tally.total, new=tally.new, sent=tally.sent, seeded=seeded,
                        changed=tally.changed, failed=failed, by_source=by_source,
                        reasons=reasons, idle=idle)
    if dry_run:
        return replace(result, sent=0)
    if seeded:
        # При явном --seed это действие оператора: сообщать в чат не о чем.
        if tally.new and not seed:
            notifier.send(
                f"✅ Мониторинг запущен. В выдаче сейчас {tally.new} груз(ов), "
                "они приняты за базовый уровень — уведомления пойдут только про новые."
            )
        return replace(result, sent=0, changed=0)
    return result

# Разбор прочитанного — под одним замком: биржи дочитываются в разных потоках, а
# память о показанных грузах одна.
_DELIVERY_LOCK = threading.RLock()
# Сколько конец цикла ждёт фоновые разборы (обычно доли секунды — пока уходят сообщения).
DELIVERY_WAIT_SECONDS = 60


@dataclass(frozen=True)
class _Post:
    """С чем разбирать прочитанное: настройки цикла, в котором его разбирают."""

    config: Config
    notifier: object
    rules: object = None
    # Биржи в настройках цикла: снятую, пока она читалась, в фоне не разбираем.
    names: frozenset[str] = frozenset()
    new_routes: tuple[str, ...] = ()
    # False — только запомнить (пауза, первый запуск): в чат ничего.
    send: bool = True
    # Пробный прогон: только посчитать, ни памяти, ни чата.
    count_only: bool = False


@dataclass(frozen=True)
class _Batch:
    """Выдача одной биржи за одно чтение."""

    source: SearchConfig
    loads: tuple[Load, ...]
    # Направления, которые не прочитались: про их грузы «пропали» не судим.
    broken: frozenset[str] = frozenset()
    # Когда биржа ответила (time.monotonic) — для строки «⚡ … в чате через N с».
    found_at: float | None = None


@dataclass(frozen=True)
class _Tally:
    """Сколько разобрано и отправлено с прошлого итога цикла."""

    total: int = 0
    new: int = 0
    sent: int = 0
    changed: int = 0


class _Deliveries:
    """Счёт разборов, идущих в потоках чтения: итог цикла дожидается, пока они допишут."""

    def __init__(self) -> None:
        self._done = threading.Condition()
        self._running = 0

    def begin(self) -> None:
        with self._done:
            self._running += 1

    def end(self) -> None:
        with self._done:
            self._running -= 1
            self._done.notify_all()

    def wait(self, timeout: float) -> bool:
        with self._done:
            return self._done.wait_for(lambda: self._running <= 0, timeout)


_TALLY = _Tally()
# Счёт, память и утренняя сводка — под своими короткими замками: начало и итог цикла
# не ждут, пока фоновый разбор дошлёт сообщения.
_TALLY_LOCK = threading.Lock()
_STORE_LOCK = threading.RLock()
_DIGEST_LOCK = threading.Lock()
_DELIVERIES = _Deliveries()
# Ошибка разбора в фоне (не принял Telegram) — цикл поднимет её у себя.
_ASIDE_ERRORS: list[BaseException] = []
# Когда ушло последнее уведомление о грузе: пауза держится и между биржами.
_LAST_SENT = 0.0
# Настройки последнего цикла — по ним разбирают биржи, дочитавшиеся в фоне.
# None — разбирать в фоне нельзя: цикл соберёт всё сам и разберёт вместе.
_POST: _Post | None = None
# Память о показанных грузах: с диска — только если файл поменяли со стороны.
_STORE: dict[Path, tuple[tuple[int, int] | None, SeenStore]] = {}


def _set_post(post: _Post | None) -> None:
    global _POST
    _POST = post


def _count(**more: int) -> None:
    """Добавляет к итогу цикла."""
    global _TALLY
    with _TALLY_LOCK:
        _TALLY = replace(_TALLY, **{name: getattr(_TALLY, name) + value
                                     for name, value in more.items()})


def _take_tally() -> _Tally:
    """Итог с прошлого раза; счёт начинается заново."""
    global _TALLY
    with _TALLY_LOCK:
        tally, _TALLY = _TALLY, _Tally()
    return tally


def _take_aside_error() -> BaseException | None:
    """Первая ошибка фоновых разборов с прошлого раза (остальные — та же беда)."""
    with _TALLY_LOCK:
        errors = list(_ASIDE_ERRORS)
        _ASIDE_ERRORS.clear()
    return errors[0] if errors else None


def _pause_between_messages() -> None:
    """Не чаще SEND_PAUSE_SECONDS между уведомлениями — и у разных бирж подряд."""
    global _LAST_SENT
    left = SEND_PAUSE_SECONDS - (time.monotonic() - _LAST_SENT)
    if left > 0:
        time.sleep(left)
    _LAST_SENT = time.monotonic()


def _file_stamp(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _store_now(config: Config) -> SeenStore:
    """Память о показанных грузах — последний снимок."""
    path = config.seen_store_path
    with _STORE_LOCK:
        stamp = _file_stamp(path)
        cached = _STORE.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
        store = SeenStore.load(path)
        _STORE[path] = (stamp, store)
        return store


def _deliver(post: _Post, batches: list[_Batch], enrich=None, *, quiet: bool = False) -> None:
    """Разбирает выдачу и сразу шлёт новое: новые, вернувшиеся, сменившие статус.

    Обычно — одна биржа, только что прочитанная. Несколько — когда цикл разбирает
    всю выдачу вместе (первый запуск, новый маршрут, пробный прогон).
    :param enrich: дочитать карточки новых грузов через браузер — только из
        главного потока; читаемые запросом биржи дочитывают их сами.
    """
    with _DELIVERY_LOCK:
        config = post.config
        store = _store_now(config)
        loads = [load for batch in batches for load in batch.loads]
        # Груз пропадал с борда и вернулся — узнаём до того, как запомним новую выдачу.
        away = _returned(loads, store, config.repost_after_seconds)
        _note_presence([batch.source for batch in batches],
                       {_name(batch.source): list(batch.loads) for batch in batches},
                       {_name(batch.source): set(batch.broken) for batch in batches})
        if post.rules is not None:
            loads = post.rules.mark(post.rules.apply(loads))
        fresh = select_new(loads, store)
        again = _again(loads, fresh, away)
        changed = [(load, was) for load, was in select_changed(loads, store)
                   if load.key not in away]
        settled: list[Load] = []
        notify = read_notify(config.search_config_path)
        STATUS_WATCH.configure(confirm_reads=notify.status_confirm,
                               cooldown_minutes=notify.status_cooldown)
        if not post.count_only:
            # «Скачущий» статус в чат не идёт: смена — два чтения подряд, раз в 15 мин на груз.
            changed, settled = STATUS_WATCH.settle(changed, [load.key for load in loads])
        routine = quiet and not (fresh or again or changed)
        (LOG.debug if routine else LOG.info)(
            "%s: грузов %s, новых %s, вернулись %s, сменили статус %s",
            ", ".join(_name(batch.source) for batch in batches),
            len(loads), len(fresh), len(again), len(changed))
        fresh = fresh + again
        again_notes = {load.key: away_text(away[load.key]) for load in again}
        if enrich is not None and fresh:
            fresh = enrich(fresh)
        _count(total=len(loads))
        if post.count_only or not post.send:
            _count(new=len(fresh), changed=len(changed))
        if post.count_only:
            return
        if settled:
            store = _remember(config, store, _marks(settled))
        if not post.send:
            _remember(config, store, _still_there(loads, store) + _marks(fresh))
            if fresh:
                LOG.info("Записано как виденные: %s груз(ов)", len(fresh))
            return
        found_at = {batch.source.slug: batch.found_at for batch in batches if batch.found_at}
        _send_new(post, store, loads, fresh, changed, again_notes, found_at=found_at)


def _send_new(post: _Post, store: SeenStore, loads: list[Load], fresh: list[Load],
              changed: list[tuple[Load, str]], again_notes: dict[str, str], *,
              found_at: Mapping[str, float] | None = None) -> None:
    """Новое — в Telegram (и в G-chat, если включена автоотправка); показанное — в память.

    :param found_at: когда ответила каждая биржа (slug → time.monotonic) — для строки
        о скорости в журнале.
    """
    config, notifier = post.config, post.notifier
    # Только что добавленный маршрут: лучшие грузы сразу, остальные — молча в память.
    fresh, quiet, notes = first_look(fresh, post.new_routes)
    for text in notes:
        _say(notifier, escape(text))
    store = _remember(config, store, _marks(quiet))

    # Тихие часы: только 🔥 (или ничего), остальное — в утреннюю сводку.
    night = quiet_mode_now(post.rules)
    if night:
        fresh, held = hold_for_night(fresh, night)
        if night == QUIET_SILENT:
            changed = []
        if held:
            store = _remember(config, store, _marks(held))
            with _DIGEST_LOCK:
                keep_for_morning(_digest_path(config), held)
            LOG.info("Тихие часы: отложено до утра %s груз(ов)", len(held))
    _count(new=len(fresh), changed=len(changed))

    delivered: list[tuple[str, str]] = []
    offer = gchat_settings(config.search_config_path)
    notify = read_notify(config.search_config_path)
    try:
        for load, note, why_sent in _to_send(fresh, changed, again_notes):
            if not notify.sends(why_sent):
                # Такие грузы выключены в «Уведомлениях»: запоминаем молча, чтобы не всплывали.
                delivered.extend(load.marks())
                continue
            # Автоотправка — раньше всего: брокер видит номер, пока уведомление ещё идёт к
            # вам. Новый или вернувшийся груз (смену статуса — нет).
            if why_sent != "changed" and offer.wants(load):
                _autosend(load, note, why_sent)
            # Уведомление на компьютере: окно программы берёт его из ленты по отметке —
            # пишем до Telegram, чтобы окно не ждало отправки (и паузы между сообщениями).
            desktop = notify.desktop_wants(load)
            if desktop:
                _to_feed(config, load, note, why_sent, desktop=True)
            button = offer.offered_for(load.source)
            if button:
                _ready_for_the_button(load)
            _pause_between_messages()
            sent = _send_load(notifier, load, note, gchat=button,
                              notify=notify, changed=why_sent == "changed")
            if sent and not desktop:
                _to_feed(config, load, note, why_sent, desktop=False)
            if sent or desktop:
                _count(sent=1)
            if sent and load.source in (found_at or {}):
                _log_speed(load, found_at[load.source])
            delivered.extend(load.marks())
    finally:
        # Помечаем виденным ровно то, что реально ушло: если отправка оборвалась
        # на середине, остаток догонит следующее чтение, а доставленное не задублится.
        # Заодно дописываем тип брони тем грузам, у которых его ещё не знали, —
        # без этого смену статуса было бы не с чем сравнивать.
        # Продление — первым: позже в списке — свежее (тип брони после смены статуса).
        _remember(config, store,
                  _still_there(loads, store) + _backfill(loads, store) + delivered)


# Груз уже в ленте окна, а Telegram его не принял — следующая попытка не должна дать окну
# второе уведомление о нём же. Ключ — (груз, почему прислан, пометка): вторая смена
# статуса — другая пометка, она в ленту попадёт. Время — time.monotonic().
FEED_REPEAT_SECONDS = 10 * 60
_FED: dict[tuple[str, str, str], float] = {}
_FED_LOCK = threading.Lock()


def _to_feed(config: Config, load: Load, note: str, why: str, *, desktop: bool) -> None:
    """Груз — в ленту (вкладка «Грузы» и уведомление окна), не чаще раза на попытку."""
    moment = time.monotonic()
    with _FED_LOCK:
        for key in [key for key, at in _FED.items() if moment - at > FEED_REPEAT_SECONDS]:
            del _FED[key]
        key = (load.key, why, note)
        if key in _FED:
            return
        _FED[key] = moment
    add_to_feed(config.seen_store_path.with_name(FEED_NAME),
                {**feed_entry(load, note, why=why), "desktop": desktop})


def _log_speed(load: Load, found_at: float) -> None:
    """«⚡ Emerge 123: в чате через 0.06 с после ответа биржи, выложен 2 с назад»."""
    age = _posted_seconds(load.posted)
    LOG.info("⚡ %s %s: в чате через %.2f с после ответа биржи%s",
             load.source_name or load.source, load.load_id, time.monotonic() - found_at,
             f", выложен {age:.0f} с назад" if age is not None else "")


def _posted_seconds(posted: str) -> float | None:
    """Сколько секунд назад биржа выложила груз — если она дала время с часовым поясом."""
    text = str(posted or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    seconds = (datetime.now(timezone.utc) - moment).total_seconds()
    return seconds if seconds >= 0 else None


# Как часто отмечать, что показанный груз всё ещё на борде: память о нём живёт
# SEEN_TTL_DAYS с последнего раза, когда его видели, — а не с первого показа.
SEEN_REFRESH_SECONDS = 12 * 3600


def _still_there(loads: list[Load], store: SeenStore) -> list[tuple[str, str]]:
    """Показанные грузы, которые всё ещё на борде, — продлить им память.

    Иначе груз, висящий дольше недели (Echo ищет на месяц вперёд), через неделю
    приходил бы заново как новый.
    """
    stale = time.time() - SEEN_REFRESH_SECONDS
    return [(key, store.kind_of(key)) for load in loads for key in load.keys()
            if key in store and store.last_seen(key) < stale]


def _morning_news(config: Config, rules, notifier) -> None:
    """Ночь кончилась — сводка отложенного, раньше новых грузов."""
    if quiet_mode_now(rules):
        return
    with _DIGEST_LOCK:
        morning = morning_digest(_digest_path(config), clear=False)
        if not morning:
            return
        try:
            notifier.send(morning)
        except Exception as exc:  # noqa: BLE001 — не ушла — пошлём в следующем цикле
            LOG.warning("Утренняя сводка не ушла, повторю: %s", exc)
            return
        forget_digest(_digest_path(config))


def _digest_path(config: Config) -> Path:
    return config.seen_store_path.with_name("quiet_digest.json")


def _name(source: SearchConfig) -> str:
    return source.name or source.slug


def _say(notifier, text: str) -> None:
    """Служебное сообщение в чат; сбой чата опрос не останавливает."""
    try:
        notifier.send(text)
    except Exception as exc:  # noqa: BLE001 — не сказали, а грузы всё равно уйдут
        LOG.debug("Сообщение не ушло: %s", exc)


def _send_load(notifier, load: Load, note: str = "", *, gchat: bool = False,
               notify: NotifySettings | None = None, changed: bool = False) -> bool:
    """Уведомление о грузе: в основной чат и в дополнительные, кому он нужен.

    Основной чат — как раньше: сбой там останавливает отправку, и груз догонит следующее
    чтение. Сбой дополнительного чата только пишется в журнал. True — ушло хоть куда-то.
    """
    notify = notify or NotifySettings()
    text = format_message(load, note, hide=notify.hidden)
    sent = False
    if notify.main_wants(load):
        _post_load(notifier, text, buttons(load, gchat=gchat, hide=notify.hidden),
                   silent=notify.silent)
        sent = True
    for chat in notify.chats_for(load, changed=changed):
        target = notifier.for_chat(chat.id) if hasattr(notifier, "for_chat") else None
        if target is None:
            continue
        try:
            # Кнопок с ответом боту здесь нет: в чужом чате их нажали бы чужие люди.
            _post_load(target, text, buttons(load, hide=notify.hidden), silent=chat.silent)
        except Exception as exc:  # noqa: BLE001 — один чат не должен останавливать остальные
            LOG.warning("Чат «%s» не получил груз %s: %s", chat.name or chat.id, load.load_id,
                        str(exc).splitlines()[0][:200])
            continue
        sent = True
    return sent


def _post_load(notifier, text: str, markup: dict | None, *, silent: bool) -> None:
    extra = {}
    if markup is not None:
        extra["reply_markup"] = markup
    if silent:
        extra["silent"] = True
    notifier.send(text, **extra)


def _to_send(fresh: list[Load], changed: list[tuple[Load, str]],
             notes: dict[str, str] | None = None):
    """Что уходит в Telegram: новые (и вернувшиеся на борд) грузы и смена статуса."""
    notes = notes or {}
    for load in fresh:
        note = notes.get(load.key, "")
        yield load, note, ("again" if note else "new")
    for load, was in changed:
        yield load, kind_change_note(was, load.kind), "changed"


def _returned(loads: list[Load], store: SeenStore, after: int) -> dict[str, float]:
    """Показанные раньше грузы, которые пропадали с борда и вернулись: ключ → сколько их не было."""
    away: dict[str, float] = {}
    for load in loads:
        if not any(name in store for name in load.keys()):
            continue
        seconds = PRESENCE.returned(load, after=after)
        if seconds:
            away[load.key] = seconds
    return away


def _again(loads: list[Load], fresh: list[Load], away: dict[str, float]) -> list[Load]:
    """Вернувшиеся грузы, прошедшие правила, — без повторов и без тех, что и так новые."""
    taken = {load.key for load in fresh}
    again = []
    for load in loads:
        if load.key in away and load.key not in taken:
            taken.add(load.key)
            again.append(load)
    return again


def _note_presence(sources, found_by: dict[str, list[Load]],
                   broken_lanes: dict[str, set[str]]) -> None:
    """Запоминает, что сейчас лежит в выдаче успешно прочитанных направлений."""
    for source in sources:
        name = source.name or source.slug
        if name not in found_by:
            continue
        broken = broken_lanes.get(name, set())
        read = [lane.name for lane in source.lanes if lane.name not in broken]
        PRESENCE.update(source.slug, read, found_by[name])


def _marks(loads: list[Load]) -> list[tuple[str, str]]:
    return [mark for load in loads for mark in load.marks()]


def _backfill(loads: list[Load], store: SeenStore) -> list[tuple[str, str]]:
    """Молча дописывает знакомым грузам то, чего в памяти ещё нет.

    Записи, сделанные до появления этих возможностей, лежат без типа брони и без
    отпечатка: пока их нет, ни смену статуса распознать, ни перевыложенный груз
    отличить нельзя.
    """
    marks: list[tuple[str, str]] = []
    for load in loads:
        known = load.key in store
        if not known:
            continue
        # Тип брони — чтобы заметить смену статуса.
        if load.kind and not store.kind_of(load.key):
            marks.extend(load.marks())
        # Отпечаток — чтобы не прислать тот же груз под новым номером.
        elif load.fingerprint and load.fingerprint not in store:
            marks.append((load.fingerprint, store.kind_of(load.key)))
    return marks


def warn_about_sleeping_tabs(pages: list) -> None:
    """Предупреждает про вкладки, которые Chrome усыпил.

    У такой вкладки Playwright не знает даже адреса и работать с ней не может —
    со стороны это выглядит так, будто бот «не видит» открытую вкладку.
    """
    asleep = sum(1 for page in pages if not (getattr(page, "url", "") or ""))
    if asleep:
        LOG.warning("Chrome усыпил вкладок: %s — бот их не видит. Щёлкните по ним "
                    "или закройте: нужные сайты он откроет сам", asleep)


def _read_source(config: Config, context, pages: list, source: SearchConfig,
                 auth: AuthCapture, wanted: frozenset[str],
                 store: SeenStore | None = None, *, broken: set | None = None) -> list[Load]:
    """Читает один сайт и проставляет его метку на найденные грузы.

    :param broken: сюда — направления, которые не прочитались (Uber).
    """
    # Источник без разделения на Contact CHR / Online only берёт всё подряд.
    kinds = wanted if source.use_kinds else None
    # Карточку груза читаем только для новых: раскрытие строки стоит секунды.
    # Источникам, читаемым запросом, карточка тоже нужна — раньше её забывали.
    needs_detail = _needs_detail(source, store)

    if source.mode == MODE_GRAPHQL:
        found = _read_through_api(config, context, source, needs_detail, broken=broken)
    elif config.attached:
        mine = _pages_of_source(pages, source)
        if config.open_lane_tabs:
            mine = ensure_lane_tabs(context, mine, source.lanes, config.timeout_ms,
                                    source.lane_keys, config.cdp_port)
            mine = _open_missing_plain_tabs(config, context,
                                            _pages_of_source(mine, source), source)
        found = read_open_tabs(config, context, mine, source, auth, kinds, needs_detail)
    else:
        page = pages[0]
        auth.watch(page)
        page.goto(source.find_loads_url, wait_until="domcontentloaded")
        ensure_session(page, config)
        found = fetch_loads(page, context, source, kinds=kinds, needs_detail=needs_detail)

    return [replace(load, source=source.slug, source_name=source.name) for load in found]


def forget_login_questions() -> None:
    """Сбрасывает память о просьбах войти (нужно тестам и ручному перезапуску)."""
    forget_sign_in()


def _read_through_api(config: Config, context, source: SearchConfig,
                      needs_detail, *, broken: set | None = None) -> list[Load]:
    """Читает сайт его же запросом: вкладки для этого не нужны.

    От разметки, числа вкладок и того, какая из них на переднем плане, здесь
    ничего не зависит. Вход бот берёт сам: с живой вкладки сайта, а если её нет —
    открыв свою на пару секунд.
    """
    try:
        return _ask_the_site(config, context, source, needs_detail, broken=broken)
    except SignInNeeded:
        raise   # Сайт ждёт человека: повтор только открыл бы ещё одну вкладку и сбросил паузу.
    except SessionExpired:
        # Токен мог протухнуть раньше срока — снимем заново и попробуем ещё раз.
        login_expired(source.slug)
        LOG.info("%s: вход устарел, беру свежий", source.name or source.slug)
        if broken is not None:
            broken.clear()
        return _ask_the_site(config, context, source, needs_detail, broken=broken)


def _keep_tabs_for(config: Config, context, source: SearchConfig) -> None:
    """Держит вкладки сайта по одной на направление — чтобы было где смотреть.

    В программе у биржи одна вкладка в окне: на чтение число вкладок не влияет.
    """
    if embedded.active() or not source.tabs.keep:
        return
    port = config.cdp_port
    if any(lane.url for lane in source.lanes):
        # Браузер видит и усыплённые вкладки — по нему и считаем, чтобы не плодить.
        keep_url_tabs(source.lanes, open_tab=lambda url: open_tab(port, url),
                      open_urls=lambda: [item.get("url", "") for item in list_tabs(port)],
                      keys=source.lane_keys)
        return
    keep_lane_tabs(context, source,
                   open_tab=lambda url: open_tab(port, url),
                   site_tabs=lambda: site_tab_ids(port, source.url_match),
                   live_id=lambda page: _tab_id(context, page),
                   close_tab=lambda target: close_tab(port, target))


def _tab_id(context, page) -> str:
    """Id вкладки глазами браузера — по нему отличаем живые от усыплённых."""
    try:
        session = context.new_cdp_session(page)
        try:
            info = session.send("Target.getTargetInfo")
            return str((info.get("targetInfo") or {}).get("targetId") or "")
        finally:
            session.detach()
    except Exception as exc:  # noqa: BLE001 — не узнали, значит не узнали
        LOG.debug("Id вкладки не получен: %s", exc)
        return ""


def _ask_the_site(config: Config, context, source: SearchConfig,
                  needs_detail, *, broken: set | None = None) -> list[Load]:
    if source.graphql.kind == "uber":
        return _ask_uber(config, context, source, broken=broken)
    headers = headers_for_site(context, source)
    side = side_headers(context, source)
    # Вкладки на чтение не влияют: это удобство для человека, не часть опроса.
    _keep_tabs_for(config, context, source)
    return _api_work(source, headers, needs_detail, side=side)()


# Сколько грузов биржа дала при последнем чтении: пока у неё своя пауза между
# чтениями, в отчёте цикла остаётся это число, а не ноль.
_LAST_COUNTS: dict[str, int] = {}

# Смены статуса брони: подтверждение двумя чтениями и не чаще раза в 15 мин на груз.
STATUS_WATCH = StatusWatch()
# Направления, которые не читаются: по имени и без потопа в журнале.
LANE_TROUBLE = LaneTrouble()
# Сколько грузов на каждом направлении каждой биржи — для статистики в меню.
LANE_STATS = LaneStats()
# Что сейчас не ищет — биржи и направления; человек узнаёт сразу и с напоминаниями.
SEARCH_WATCH = SearchWatch()
# Карточки новых грузов дольше этого — строка в журнале (обычно ~0,2 с, из кэша — 0).
SLOW_CARDS_SECONDS = 0.5
# Сколько раз за минуту прочиталась каждая биржа: в журнал и в меню.
READS = BoardReads()
MINUTE_LINE_SECONDS = 60.0

# Сколько запросов к биржам идёт одновременно (направления CH, Emerge, Arrive, Echo).
# При 6 потоках 37 направлений стояли в очереди: Echo читался до 28 секунд.
PARALLEL_BOARDS = 32
# Сколько цикл ждёт биржи, запущенные в нём же; кто не успел — дочитается в фоне.
COLLECT_WAIT_SECONDS = 2.5
# Чтение дольше этого — считаем, что биржа не ответила, и запускаем её заново.
INFLIGHT_LIMIT_SECONDS = 180
# Биржа, дочитанная в фоне, читается снова сама, не дожидаясь цикла: цикл ждёт Uber и
# самую медленную биржу, и быстрые (CH — 0,6 с) читались лишь раз в ~3 секунды.
CHAIN_ENABLED = True
# Безопасный темп фоновой биржи — по бюджету запросов на все её направления (`_safe_gap`).
# Раз в ~1 с при 6 направлениях (~360 запросов в минуту) CH отвечал 429 (19.11); раз в 3 с
# при 6–7 направлениях (~120–140 в минуту) CH и Emerge читались с 22.11 по 08.12 без единого
# отказа. Значит, на направление — запрос раз в LANE_REQUEST_SECONDS: 4 направления — раз
# в 2 с, 6 — раз в 3 с; но не чаще раза в BOARD_GAP_SECONDS. Попросила реже — темп
# выучивается (`PACER.pace`).
BOARD_GAP_SECONDS = 1.5
LANE_REQUEST_SECONDS = 0.5
# Направление дочиталось — его новые грузы уходят в чат сразу, не дожидаясь самого
# медленного направления биржи (замер 10.12 по вкладке Uber: в среднем на 0,3 с раньше).
# Учёт — пропавшие, вернувшиеся, смена статуса, счёт — как раньше, по всей бирже.
EARLY_SEND = True
# Биржу с интервалом длиннее этого ведёт цикл, как раньше (Echo — раз в 30 с).
CHAIN_MAX_GAP_SECONDS = 10.0
CHAIN_SLACK_SECONDS = 0.05


@dataclass
class _Reading:
    """Чтение одной биржи в фоновых потоках — может пережить несколько циклов."""

    source: SearchConfig
    started: float
    futures: list = field(default_factory=list)
    finished: float | None = None
    # Запущено не циклом, а следом за прошлым чтением этой же биржи: цикл его не ждёт.
    chained: bool = False

    def mark_finished(self, _future) -> None:
        if all(future.done() for future in self.futures):
            self.finished = self.finished or time.monotonic()
            _hand_over_aside(self)

    @property
    def done(self) -> bool:
        return all(future.done() for future in self.futures)

    @property
    def overdue(self) -> bool:
        return not self.done and time.monotonic() - self.started > INFLIGHT_LIMIT_SECONDS


# Перехват входа для бирж, читаемых со страницы, — один на биржу на весь сеанс.
_AUTHS: dict[str, AuthCapture] = {}

# Биржи, которые сейчас читаются в фоне, — по имени. Забирает чтение либо цикл,
# либо поток, где оно дочиталось, — кто первый, под этим замком.
_INFLIGHT: dict[str, _Reading] = {}
_INFLIGHT_LOCK = threading.RLock()
# Сколько биржа читалась в прошлый раз: медленную цикл и не ждёт.
_TOOK: dict[str, float] = {}
_POOL: ThreadPoolExecutor | None = None
# Свежие настройки фоновых бирж по имени: их обновляет каждый цикл. Нет биржи — её
# убрали из настроек, и сама она больше не перезапускается.
_LATEST: dict[str, SearchConfig] = {}


def _board_pool() -> ThreadPoolExecutor:
    """Общие потоки для чтения бирж — на весь сеанс, а не на каждый цикл."""
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(max_workers=PARALLEL_BOARDS, thread_name_prefix="board")
    return _POOL


def _ready_readings(cycle_started: float) -> list[tuple[str, _Reading]]:
    """Чтения, которые можно разбирать: готовые и безнадёжно зависшие.

    Ждём только биржи, запущенные в этом цикле, и не дольше COLLECT_WAIT_SECONDS:
    медленная биржа с прошлых циклов цикл не задерживает.
    """
    with _INFLIGHT_LOCK:
        running = list(_INFLIGHT.items())
    fresh = [future for name, reading in running
             if reading.started >= cycle_started and not reading.chained
             and _TOOK.get(name, 0.0) <= COLLECT_WAIT_SECONDS
             for future in reading.futures]
    if fresh:
        wait(fresh, timeout=COLLECT_WAIT_SECONDS)
    with _INFLIGHT_LOCK:
        ready = [name for name, reading in _INFLIGHT.items() if reading.done or reading.overdue]
        return [(name, _finish(name)) for name in ready]


def _finish(name: str) -> _Reading:
    """Снимает чтение с учёта и запоминает, сколько оно шло."""
    with _INFLIGHT_LOCK:
        reading = _INFLIGHT.pop(name)
    if reading.done:
        _TOOK[name] = (reading.finished or time.monotonic()) - reading.started
    return reading


def _take_done(name: str) -> _Reading | None:
    """Готовое чтение биржи, если его ещё не забрал поток, где оно дочиталось."""
    with _INFLIGHT_LOCK:
        reading = _INFLIGHT.get(name)
        return _finish(name) if reading is not None and reading.done else None


def _is_reading(name: str) -> bool:
    with _INFLIGHT_LOCK:
        return name in _INFLIGHT


def _hand_over_aside(reading: _Reading) -> None:
    """Биржа дочиталась в фоне — её грузы разбираются и уходят тут же, в этом потоке.

    Протухший вход и полный провал остаются циклу: перечитать с новым входом можно
    только через браузер, а о сбое биржи цикл сообщает сам.
    """
    post = _POST
    source = reading.source
    name = _name(source)
    if post is None or name not in post.names or not _readable_aside(reading):
        return                              # разберёт цикл (или выбросит снятую биржу)
    if post.send and is_paused(_pause_path(post.config)):
        # Паузу нажали после прошлого цикла: грузы запоминаем, в чат — ничего.
        post = replace(post, send=False)
    with _INFLIGHT_LOCK:
        if _INFLIGHT.get(name) is not reading:
            return                          # цикл уже забрал это чтение сам
        _finish(name)
        _DELIVERIES.begin()
    try:
        broken: set[str] = set()
        found = _result_or_retry(None, source, reading.futures, None, broken)
        PACER.fine(source.slug)
        _log_took(source, {name: reading.started}, reading.finished, quiet=reading.chained)
        _LAST_COUNTS[name] = len(found)
        LANE_STATS.note(name, found, broken=broken)
        READS.read(name)
        _signed_in(post.config, source)
        loads = tuple(replace(load, source=source.slug, source_name=source.name)
                      for load in found)
        _deliver(post, [_Batch(source=source, loads=loads, broken=frozenset(broken),
                               found_at=reading.finished)],
                 quiet=reading.chained)
        _chain_next(name, reading)
    except Exception as exc:  # noqa: BLE001 — поток чтения не должен падать молча
        LOG.exception("%s: грузы не разобраны: %s", name, exc)
        with _TALLY_LOCK:
            _ASIDE_ERRORS.append(exc)
    finally:
        _DELIVERIES.end()


def _remember_latest(sources) -> None:
    """Какие фоновые биржи сейчас в настройках и с какими параметрами."""
    with _INFLIGHT_LOCK:
        _LATEST.clear()
        _LATEST.update({_name(source): source for source in sources if _reads_aside(source)})


def _every(source: SearchConfig) -> float:
    """Не чаще чем раз во столько секунд читать биржу: её свой интервал из настроек,
    безопасный темп фоновых бирж и то, чему научили отказы 429."""
    floor = _safe_gap(source) if _reads_aside(source) else 0.0
    return max(float(source.min_interval_seconds or 0), PACER.pace(source.slug, floor=floor))


def _safe_gap(source: SearchConfig) -> float:
    """Темп фоновой биржи без отказов: проверенный бюджет запросов на её направления."""
    if BOARD_GAP_SECONDS <= 0:
        return 0.0
    return max(BOARD_GAP_SECONDS, len(source.lanes) * LANE_REQUEST_SECONDS)


def _later(delay: float, action) -> None:
    timer = threading.Timer(max(0.0, delay), action)
    timer.daemon = True
    timer.start()


def _chain_next(name: str, done: _Reading) -> None:
    """Биржа дочиталась и разобрана — следующее её чтение через `_every` от начала прошлого."""
    if not CHAIN_ENABLED or _POST is None:
        return
    with _INFLIGHT_LOCK:
        source = _LATEST.get(name)
    if source is None:
        return
    gap = _every(source)
    if gap > CHAIN_MAX_GAP_SECONDS:
        return
    # Чуть позже срока: таймер не должен прийти раньше, чем биржа станет «пора».
    _later(gap - (time.monotonic() - done.started) + CHAIN_SLACK_SECONDS,
           lambda: _start_chained(name))


def _start_chained(name: str) -> None:
    """Следующее чтение фоновой биржи без цикла. Что-то не так — она ждёт цикла, как раньше:
    протух вход (обновить его можно только через браузер), биржа отдыхает, её сняли."""
    post = _POST
    with _INFLIGHT_LOCK:
        source = _LATEST.get(name)
    if not CHAIN_ENABLED or post is None or source is None or name not in post.names:
        return
    if PACER.resting(source.slug) or not PACER.due(source.slug, _every(source)):
        return
    headers = cached_headers(source)
    side = cached_side_headers(source)
    if headers is None or side is None:
        return
    needs = _needs_detail(source, _store_now(post.config))
    with _INFLIGHT_LOCK:
        if name in _INFLIGHT:
            return                          # цикл уже запустил её сам
        PACER.started(source.slug)
        reading = _Reading(source=source, started=time.monotonic(), chained=True)
        parts = _by_lane(source)
        reading.futures = [_board_pool().submit(_api_work(part, headers, needs, side=side))
                           for part in parts]
        _INFLIGHT[name] = reading
    _follow(reading, parts)


def _follow(reading: _Reading, parts: list[SearchConfig]) -> None:
    """Направление дочиталось — его новые грузы сразу в чат; вся биржа — в общий разбор."""
    for future, part in zip(reading.futures, parts):
        if len(parts) > 1:
            future.add_done_callback(
                lambda done, part=part: _send_early(reading.source, part, done))
        future.add_done_callback(reading.mark_finished)


def _send_early(source: SearchConfig, part: SearchConfig, future) -> None:
    """Новые грузы одного направления — в чат, пока остальные направления ещё читаются.

    Не ушло — не беда: груз не запомнен и уйдёт с общим разбором биржи, как раньше.
    """
    post = _POST
    name = _name(source)
    try:
        if _may_send_early(post, name, future):
            _send_lane(post, source, part, future.result())
    except Exception as exc:  # noqa: BLE001 — уйдёт с общим разбором биржи
        LOG.warning("%s: сразу не отправилось — уйдёт с общим разбором: %s", name,
                    str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__)


def _send_lane(post: _Post, source: SearchConfig, part: SearchConfig, found) -> None:
    """Новые грузы дочитанного направления — в чат. Учёт пропавших, вернувшихся и смены
    статуса — общему разбору биржи: ему нужна вся её выдача."""
    found_at = time.monotonic()
    loads = [replace(load, source=source.slug, source_name=source.name) for load in found]
    if not loads:
        return
    name = _name(source)
    _DELIVERIES.begin()
    try:
        with _DELIVERY_LOCK:
            store = _store_now(post.config)
            if post.rules is not None:
                loads = post.rules.mark(post.rules.apply(loads))
            fresh = select_new(loads, store)
            if not fresh:
                return
            LOG.info("%s: новых %s по «%s» — отправляю, не дожидаясь остальных направлений",
                     name, len(fresh), part.lanes[0].name if part.lanes else "")
            _send_new(post, store, loads, fresh, [], {}, found_at={source.slug: found_at})
    finally:
        _DELIVERIES.end()


def _may_send_early(post: _Post | None, name: str, future) -> bool:
    """Сразу — только обычные новые грузы: пауза, тихие часы, новый маршрут и сбои
    направления остаются общему разбору."""
    if not EARLY_SEND or post is None or not post.send or post.count_only:
        return False
    if name not in post.names or post.new_routes:
        return False
    if future.cancelled() or future.exception() is not None:
        return False
    return not (is_paused(_pause_path(post.config)) or quiet_mode_now(post.rules))


def _pause_path(config: Config) -> Path:
    """Тот же файл паузы, что ведёт `run_forever`."""
    return config.seen_store_path.with_name("pause.json")


# Вкладку со страницы входа возвращаем на биржу не чаще этого: вдруг сайт снова шлёт на вход.
LOGIN_TAB_RETURN_SECONDS = 300
# Биржа считается читающейся, если читалась не раньше стольких секунд назад.
READ_RECENTLY_SECONDS = 120
_RETURNED: dict[str, float] = {}


def _back_from_login(context, sources, *, reads: dict, down: set) -> None:
    """Биржа читается, а вкладка всё ещё на странице входа (вошли в соседней) — на биржу.

    30.11 у Echo: человек вошёл в другой вкладке, бот читал Echo, а вкладка биржи так и
    показывала вход. Код ждём или биржа не читается — вкладку входа не трогаем.
    """
    now = time.time()
    for source in sources:
        name = source.name or source.slug
        mark = getattr(getattr(source, "login", None), "page_match", "") or ""
        last = float((reads.get(name) or {}).get("at") or 0)
        if (not mark or not getattr(source, "find_loads_url", "") or name in down
                or now - last > READ_RECENTLY_SECONDS or CODES.is_waiting(source.slug)
                or renewing(source.slug)        # вкладка сама идёт за входом — не сбиваем
                or now - _RETURNED.get(source.slug, 0.0) < LOGIN_TAB_RETURN_SECONDS):
            continue
        stuck = [page for page in list(getattr(context, "pages", []) or [])
                 if mark in (getattr(page, "url", "") or "")]
        if not stuck:
            continue
        _RETURNED[source.slug] = now
        for page in stuck:
            try:
                page.goto(source.find_loads_url, wait_until="commit", timeout=10_000)
                LOG.info("%s: вход живой, а вкладка была на странице входа — вернул на биржу", name)
            except Exception as exc:  # noqa: BLE001 — вкладку могли закрыть
                LOG.debug("%s: вкладка входа не вернулась: %s", name, exc)


def _signed_in(config: Config, source: SearchConfig) -> None:
    """Биржа прочиталась: неудачные попытки автовхода больше не в счёт, «нужен код» снят."""
    ATTENTION.clear(source.slug)
    if source.autologin:
        autologin.signed_in(config.seen_store_path.with_name(autologin.STATE_NAME), source.slug)


def _readable_aside(reading: _Reading) -> bool:
    """Вход живой и хоть одно направление прочиталось — разбор браузера не требует."""
    errors = [_error_of(future) for future in reading.futures]
    if any(isinstance(error, SessionExpired) for error in errors):
        return False
    return any(error is None for error in errors)


def _error_of(future) -> BaseException | None:
    try:
        return future.exception(timeout=0)
    except Exception as exc:  # noqa: BLE001 — отменён или не готов: считаем ошибкой
        return exc


def _reads_aside(source: SearchConfig) -> bool:
    """Читается одними сетевыми запросами — значит, можно в отдельном потоке."""
    return source.mode == MODE_GRAPHQL and source.graphql.kind != "uber"


def _needs_detail(source: SearchConfig, store: SeenStore | None):
    """Карточку тянем для новых грузов и для сменивших способ брони: они уходят в чат."""
    if store is None or not (source.dom.expand or source.mode == MODE_GRAPHQL):
        return None

    def needs(load, _store=store, _slug=source.slug):
        key = replace(load, source=_slug).key
        if key not in _store:
            return True
        # Contact CHR ↔ Online only: уведомление уйдёт снова, и в нём нужно, что везут.
        was = _store.kind_of(key)
        return bool(was and load.kind and was != load.kind)

    return needs


def _api_work(source: SearchConfig, headers: dict, needs_detail, *, side=None):
    """Чтение биржи без браузера — только запросы. Возвращает функцию для потока.

    :param side: вход для остальных серверов сайта (`capture_also`) — у Echo там цены.
    """
    def work() -> list[Load]:
        if source.graphql.kind == "echo":
            return _only_near_lanes(_echo_loads(source, headers, side or {}, needs_detail),
                                    source)
        if source.graphql.kind == "ch":
            loads = fetch_ch_loads(
                lambda body: post_json(source.graphql.url, headers, body, name="search"),
                source.lanes)
            return _only_near_lanes(_with_cards(loads, source, headers, needs_detail), source)
        client = GraphQL(url=source.graphql.url, headers=headers)
        if source.graphql.kind == "emerge":
            loads = fetch_emerge_loads(client, source.lanes,
                                       page_size=source.graphql.page_size)
        else:
            loads = fetch_arrive_loads(client, source.lanes, needs_detail=needs_detail,
                                       page_size=source.graphql.page_size,
                                       detail_limit=source.graphql.detail_limit,
                                       on_type=_type_watch(source))
        return _only_near_lanes(loads, source)

    return work


def _echo_loads(source: SearchConfig, headers: dict, side: dict, needs_detail) -> list[Load]:
    """Echo: поиск на одном сервере, цены Book Now — на другом, со своим ключом."""
    carrier = carrier_of(source.find_loads_url)
    price_headers = next((found for found in side.values() if found.get("authorization")), {})
    price = None
    if carrier and price_headers:
        url = ECHO_PRICE_URL.format(carrier=carrier)

        def price(body):
            try:
                return post_json(url, {**price_headers, "content-type": "application/json"},
                                 body, name="echo price")
            except SessionExpired:
                # Ключ цен протух — снимем вход заново со следующего цикла.
                login_expired(source.slug)
                raise
    return fetch_echo_loads(
        lambda body: post_json(source.graphql.url,
                               {**headers, "content-type": "application/json"},
                               body, name="echo search"),
        source.lanes, carrier_id=carrier, price=price, needs_detail=needs_detail,
        price_limit=source.graphql.detail_limit)


def _log_took(source: SearchConfig, clock: dict, done: float | None = None, *,
              quiet: bool = False) -> None:
    """Сколько читалась биржа — по журналу видно, кто тормозит цикл.

    :param quiet: биржа читается сама раз в секунду — такие строки в журнал не пишем,
        иначе он крутился бы за час и прятал то, что важно.
    """
    name = source.name or source.slug
    if name in clock:
        (LOG.debug if quiet else LOG.info)("%s: %s направл. за %.1f с", name, len(source.lanes),
                                           (done or time.monotonic()) - clock[name])


def _by_lane(source: SearchConfig) -> list[SearchConfig]:
    """Каждое направление — отдельной работой: они независимы и идут одновременно."""
    if len(source.lanes) <= 1:
        return [source]
    return [replace(source, lanes=(lane,)) for lane in source.lanes]


def _result_or_retry(context, source: SearchConfig, futures, store,
                     broken: set | None = None) -> list[Load]:
    """Ответы из потоков в порядке направлений. Вход протух — берём свежий и читаем заново.

    Сбой одного направления не прячет грузы остальных: биржа считается
    непрочитанной, только если не прочиталось ни одно.
    """
    try:
        results = [_lane_result(future) for future in futures]
        problems = [result for result in results if isinstance(result, Exception)]
        if problems and len(problems) == len(results):
            raise problems[0]
        _note_lanes(source, results)
        if broken is not None:
            broken.update(lane for lane, result in zip(_lane_names(source, len(results)),
                                                        results)
                          if isinstance(result, Exception))
        if _should_rest(problems, len(results)):
            # Сайт просит реже или перегружен на половине направлений — отдых всей бирже.
            LOG.warning("%s: сайт просит реже — пауза %s с", source.name or source.slug,
                        PACER.slowed(source.slug))
        return [load for result in results if not isinstance(result, Exception)
                for load in result]
    except SessionExpired:
        login_expired(source.slug)
        LOG.info("%s: вход устарел, беру свежий", source.name or source.slug)
        return _api_work(source, headers_for_site(context, source),
                         _needs_detail(source, store),
                         side=side_headers(context, source))()


def _watch_lanes(source: SearchConfig, broken) -> None:
    """Направления биржи из главного потока: какие не прочитались (без подробной причины)."""
    board = source.name or source.slug
    SEARCH_WATCH.keep_lanes(board, [lane.name for lane in source.lanes])
    for lane in source.lanes:
        if lane.name in set(broken or ()):
            SEARCH_WATCH.lane_failed(board, lane.name, "биржа не ответила по этому направлению")
        else:
            SEARCH_WATCH.lane_fine(board, lane.name)


def _type_watch(source: SearchConfig):
    """Arrive: у направления несколько типов трейлера — какой из них не ищется."""
    board = source.name or source.slug

    def told(lane: str, kind: str, error: str | None) -> None:
        name = f"{lane} · {kind}"
        if error:
            SEARCH_WATCH.lane_failed(board, name, error)
        else:
            SEARCH_WATCH.lane_fine(board, name)

    return told


def _watch_boards(notifier, result: PollResult, remind_minutes: int) -> None:
    """Биржи после круга опроса — и всё, что пора сказать про биржи и направления."""
    SEARCH_WATCH.configure(remind_minutes=remind_minutes)
    failed = set(result.failed)
    for name in result.failed:
        SEARCH_WATCH.board_failed(name, (result.reasons or {}).get(name, ""))
    for name in result.by_source or {}:
        if name not in failed and name not in set(result.idle or ()):
            SEARCH_WATCH.board_fine(name)
    told = SEARCH_WATCH.messages()
    if told:
        _say(notifier, escape("\n\n".join(told)))


def _note_lanes(source: SearchConfig, results: list) -> None:
    """Сбойные направления — в журнал по имени и без повторов каждые 3 секунды."""
    board = source.name or source.slug
    names = _lane_names(source, len(results))
    for lane, result in zip(names, results):
        if isinstance(result, Exception):
            line = LANE_TROUBLE.failed(board, lane, str(result).splitlines()[0][:200])
            if line:
                LOG.error("%s", line)
    for line in LANE_TROUBLE.recovered(board, [lane for lane, result in zip(names, results)
                                               if not isinstance(result, Exception)]):
        LOG.info("%s", line)
    SEARCH_WATCH.keep_lanes(board, [lane.name for lane in source.lanes])
    for lane, result in zip(names, results):
        if isinstance(result, Exception):
            SEARCH_WATCH.lane_failed(board, lane, str(result).splitlines()[0][:200])
        else:
            SEARCH_WATCH.lane_fine(board, lane)


def _lane_names(source: SearchConfig, count: int) -> list[str]:
    """Имена направлений в том порядке, в каком они ушли в работу (`_by_lane`)."""
    if count == len(source.lanes):
        return [lane.name for lane in source.lanes]
    return [lane.name for lane in source.lanes][:count] or [""] * count


def _should_rest(problems: list, total: int) -> bool:
    """Отдых бирже: она прямо просит реже (429) или «перегружена» хотя бы половина
    направлений. Одна случайная 522 у CH не должна останавливать CH на минуту."""
    limited = [problem for problem in problems if isinstance(problem, RateLimited)]
    if any(getattr(problem, "status", 429) == 429 for problem in limited):
        return True
    return bool(limited) and len(limited) * 2 >= total


def _lane_result(future):
    """Грузы направления или его ошибка. Протухший вход — сразу наверх, на перечтение."""
    try:
        return future.result()
    except SessionExpired:
        raise
    except Exception as exc:  # noqa: BLE001 — решает вызывающий: одно или все
        return exc


def _keep_tabs_quietly(config: Config, context, source: SearchConfig) -> None:
    """Вкладки — удобство для человека: их сбой чтению не мешает."""
    try:
        _keep_tabs_for(config, context, source)
    except Exception as exc:  # noqa: BLE001 — вкладки не важнее грузов
        LOG.debug("%s: вкладки не поправились: %s", source.name or source.slug, exc)


# Номер перевозчика Uber не меняется — спрашиваем его один раз на сеанс.
_UBER_CARRIER: dict[str, str] = {}


def _ask_uber(config: Config, context, source: SearchConfig, *,
              broken: set | None = None) -> list[Load]:
    """Uber: запросы уходят из вкладки сайта — куки подставляет сам браузер."""
    _keep_tabs_for(config, context, source)
    with site_page(context, source) as page:
        def post(method, body):
            return page_post(page, source.graphql.url, method, body)

        try:
            carrier = _UBER_CARRIER.get(source.slug) or uber_carrier(post)
            _UBER_CARRIER[source.slug] = carrier
            loads = fetch_uber_loads(
                post, source.lanes, carrier=carrier, broken=broken,
                on_lane=lambda lane, found: _send_from_tab(source, lane, found),
                post_many=lambda method, bodies, **how: page_post_many(page, source.graphql.url,
                                                                       method, bodies, **how))
        except SessionExpired:
            _UBER_CARRIER.pop(source.slug, None)
            raise
    return _only_near_lanes(loads, source)


def _send_from_tab(source: SearchConfig, lane, loads: list[Load]) -> None:
    """Направление Uber ответило — его новые грузы в чат из фонового потока: вкладка тем временем
    читает остальные направления."""
    if not EARLY_SEND or _POST is None or not loads:
        return
    part = replace(source, lanes=(lane,))
    ready: Future = Future()
    ready.set_result(_only_near_lanes(loads, part))
    _board_pool().submit(_send_early, source, part, ready)


def _with_cards(loads: list[Load], source: SearchConfig, headers, needs_detail) -> list[Load]:
    """Карточки новых грузов: в выдаче нет commodity, оно только в карточке."""
    settings = source.detail
    if needs_detail is None or not settings.active:
        return loads

    wanted = [index for index, load in enumerate(loads)
              if load.load_id and needs_detail(load)][:source.graphql.detail_limit]
    if not wanted:
        return loads
    started = time.monotonic()
    filled = fill_in(loads, wanted, lambda load: _card_of(load, settings, headers))
    # Сколько новый груз ждёт карточку перед отправкой. Замер 21.11: у CH ~0,2 с — это
    # дешевле, чем слать без «что везут»; в журнал — только медленные.
    took = time.monotonic() - started
    (LOG.info if took >= SLOW_CARDS_SECONDS else LOG.debug)(
        "%s: карточки %s шт. за %.2f с", source.name or source.slug, len(wanted), took)
    return filled


def _card_of(load: Load, settings, headers) -> Load:
    key = f"{load.source or 'card'}:{load.load_id}:{settings.url_template}"
    payload = CARDS.get(key)
    if payload is None:
        try:
            payload = get_json(settings.url_template.format(load_id=load.load_id), headers,
                               name="карточка")
        except Exception as exc:  # noqa: BLE001 — без карточки груз всё равно уйдёт
            LOG.debug("Карточка %s не прочиталась: %s", load.load_id, exc)
            return load
        if payload:
            CARDS.put(key, payload)
    values = {name: first_value(payload, paths) for name, paths in settings.field_map.items()
              if name in Load.__dataclass_fields__}
    filled = {name: value for name, value in values.items() if value}
    return replace(load, **filled) if filled else load


def _only_near_lanes(loads: list[Load], source: SearchConfig) -> list[Load]:
    """Тот же отбор по расстоянию, что и у сайтов, читаемых по разметке."""
    kept: list[Load] = []
    for lane in source.lanes:
        mine = [load for load in loads if load.lane == lane.name]
        kept.extend(keep_near_lane(mine, source.max_lane_miles, lane))
    strays = [load for load in loads if all(load.lane != lane.name for lane in source.lanes)]
    return kept + strays


def _open_missing_plain_tabs(config: Config, context, pages: list,
                             source: SearchConfig) -> list:
    """Дооткрывает вкладки сайта, у которого фильтры не лежат в адресе.

    Playwright не видит вкладки, созданные через отладочный порт, в текущем
    подключении — поэтому прочитаются они со следующего цикла. Это нормально:
    вкладки живут дальше, а направление им зададут шаги `setup`.
    """
    lanes = [lane for lane in source.lanes if not lane.url]
    missing = len(lanes) - len(pages)
    if not lanes or missing <= 0:
        return pages
    if not source.find_loads_url:
        LOG.warning("%s: нечем открыть вкладки — не задан find_loads_url", source.name)
        return pages

    LOG.info("%s: вкладок %s вместо %s — открываю недостающие (прочитаю со следующего цикла)",
             source.name, len(pages), len(lanes))
    for _ in range(missing):
        if not (config.cdp_port and open_tab(config.cdp_port, source.find_loads_url)):
            if embedded.active():
                LOG.warning("%s: окно программы не открыло вкладку", source.name)
                continue    # своя вкладка всплыла бы отдельным окном
            page = context.new_page()
            page.goto(source.find_loads_url, wait_until="domcontentloaded",
                      timeout=config.timeout_ms)
    return pages


def _wait_for_source_tabs(context, source: SearchConfig, expected: int,
                          timeout_ms: int) -> list:
    deadline = time.monotonic() + min(timeout_ms, 30_000) / 1000
    while time.monotonic() < deadline:
        mine = _pages_of_source(list(context.pages), source)
        if len(mine) >= expected:
            return mine[:expected]
        time.sleep(0.5)
    return _pages_of_source(list(context.pages), source)[:expected]


def _pages_of_source(pages: list, source: SearchConfig, *, results_only: bool = True) -> list:
    """Вкладки, относящиеся к этому сайту.

    :param results_only: сузить до вкладок с выдачей. Для входа годится любая
        вкладка сайта — лишь бы в ней был живой сеанс.
    """
    if not source.url_match:
        return list(pages)
    mine = [page for page in pages if source.url_match in (page.url or "")]
    if results_only and source.results_match:
        results = [page for page in mine if source.results_match in (page.url or "")]
        if results:
            return results
    return mine


def _enrich_by_source(context, fresh: list[Load], sources, auths) -> list[Load]:
    """Карточки грузов дозагружаются по настройкам того сайта, откуда груз."""
    by_slug = {source.slug: source for source in sources}
    enriched: list[Load] = []
    for slug, group in _group_by_source(fresh).items():
        source = by_slug.get(slug)
        if source is None or source.mode == MODE_GRAPHQL:
            # Читаемые запросом сайты дочитывают карточки сами, вместе с выдачей.
            enriched.extend(group)
            continue
        enriched.extend(enrich(context, group, source.detail, auths[slug]))
    return enriched


def _group_by_source(loads: list[Load]) -> dict[str, list[Load]]:
    groups: dict[str, list[Load]] = {}
    for load in loads:
        groups.setdefault(load.source, []).append(load)
    return groups


def read_open_tabs(config: Config, context, pages: list, search: SearchConfig,
                   auth: AuthCapture | None = None,
                   kinds: frozenset[str] | None = None,
                   needs_detail=None) -> list[Load]:
    """Читает каждую вкладку портала: три лейна — три вкладки.

    Сбой одной вкладки не отменяет остальные; разлогин — общий для всех и всплывает.
    """
    pages = _only_configured_lanes(pages, search)
    pages = _tabs_for_lanes(pages, search)
    LOG.info("%s: вкладок с выдачей %s", search.name or "Выдача", len(pages))
    if len(pages) < len(search.lanes) and not any(lane.url for lane in search.lanes):
        # Такие вкладки бот открыть не может: фильтры живут в состоянии страницы.
        LOG.warning("%s: ожидается вкладок %s, открыто %s — откройте недостающие руками",
                    search.name or "Источник", len(search.lanes), len(pages))
    collected: list[Load] = []
    failures: list[str] = []

    for index, page in enumerate(pages, start=1):
        configured = _lane_for_page(page, search)
        if configured is None:
            _setup_tab_if_needed(page, search, index)
        lane = (configured
                or _lane_from_page(page, search, index)
                or lane_from_url(page.url, fallback=f"Вкладка {index}",
                                 keys=search.lane_keys))
        # Имя у таких вкладок читается со страницы, а настройки (например радиусы)
        # лежат в конфиге — иначе лейн доедет до чтения «пустым».
        lane = _with_lane_settings(lane, search, index) if configured is None else lane
        try:
            if auth is not None:
                # Подписаться нужно ДО перезагрузки: токен ловится на её запросах.
                auth.watch(page)
            if configured and configured.url:
                # Открываем именно адрес лейна из конфига: во вкладке могли
                # остаться старые фильтры, а они должны быть едиными.
                page.goto(configured.url, wait_until="domcontentloaded",
                          timeout=config.timeout_ms)
            elif config.reload_before_read and search.reload:
                page.reload(wait_until="domcontentloaded")
            ensure_session(page, config)
            collected.extend(
                # kinds=None означает «без отбора»: так читаются сайты вроде
                # Uber, где деления на Contact CHR / Online only просто нет.
                fetch_loads(page, context, search, navigate=False, lane=lane, kinds=kinds,
                            needs_detail=needs_detail)
            )
        except (SessionExpired, ManualInterventionRequired):
            raise
        except Exception as exc:  # noqa: BLE001 — одна вкладка не должна рушить опрос
            LOG.error("Вкладка «%s» (%s): %s", lane.name, index, exc)
            failures.append(f"{lane.name}: {exc}")

    if failures and not collected:
        raise FetchError("; ".join(failures))
    return collected


def _with_lane_settings(lane: Lane, search: SearchConfig, index: int) -> Lane:
    """Переносит настройки лейна из конфига на лейн, названный по странице."""
    plain = [item for item in search.lanes if not item.url]
    if index > len(plain):
        return lane
    slot = plain[index - 1]
    if not slot.max_miles:
        return lane
    return replace(lane, max_miles=slot.max_miles)


def _setup_tab_if_needed(page, search: SearchConfig, index: int) -> None:
    """Доводит вкладку до нужного направления, если она показывает не его.

    У Emerge и Arrive вкладки неотличимы по адресу, поэтому лейны раздаются по
    порядку, а проверяется по тексту фильтров на странице (`expect`).
    """
    plain = [lane for lane in search.lanes if not lane.url]
    if index > len(plain):
        return
    lane = plain[index - 1]
    if not lane.setup or not lane.expect:
        return

    origin, destination = _page_places(page, search)
    if _matches(lane.expect, origin, destination):
        return

    LOG.info("%s: вкладка %s показывает «%s → %s» — перевожу на «%s»",
             search.name or "Источник", index, origin or "?", destination or "?", lane.name)
    apply_setup(page, lane.setup, lane.name)


def _matches(expect, origin: str, destination: str) -> bool:
    """Совпадает ли вкладка с ожидаемым направлением."""
    wanted_origin = str(expect.get("origin") or "").lower()
    wanted_destination = str(expect.get("destination") or "").lower()
    if wanted_origin and wanted_origin not in origin.lower():
        return False
    if wanted_destination and wanted_destination not in destination.lower():
        return False
    return bool(wanted_origin or wanted_destination)


def _tabs_for_lanes(pages: list, search: SearchConfig) -> list:
    """Расставляет вкладки по лейнам: вкладка i читается как направление i.

    У сайтов без фильтров в адресе (Emerge, Arrive) направление видно только в
    полях поиска, поэтому сначала берём вкладки, которые уже показывают нужное,
    а пустые места добираем остальными — их бот доведёт шагами `lane.setup`.
    Лишние вкладки просто не читаются: закрывать чужое окно бот не вправе.
    """
    plain = [lane for lane in search.lanes if not lane.url]
    if not plain:
        return pages
    if len(pages) > len(plain):
        LOG.warning("%s: открыто вкладок %s, а направлений %s — лишние не читаю",
                    search.name or "Источник", len(pages), len(plain))

    rest = list(pages)
    places: dict[int, tuple[str, str]] = {}
    slots: list = []
    for lane in plain:
        slots.append(_page_showing(lane, rest, search, places))

    ordered = []
    for page in slots:
        if page is None:
            if not rest:
                continue
            page = rest.pop(0)
        ordered.append(page)
    return ordered


def _page_showing(lane, pages: list, search: SearchConfig, places: dict):
    """Вкладка из `pages`, уже открытая на направлении лейна (и снятая из списка)."""
    if not lane.expect:
        return None
    for page in pages:
        if id(page) not in places:
            places[id(page)] = _safe_places(page, search)
        origin, destination = places[id(page)]
        if _matches(lane.expect, origin, destination):
            pages.remove(page)
            return page
    return None


def _safe_places(page, search: SearchConfig) -> tuple[str, str]:
    """Направление вкладки; сбоящая вкладка не должна рушить раздачу лейнов."""
    try:
        return _page_places(page, search)
    except Exception as exc:  # noqa: BLE001 — направление не критично
        LOG.debug("Направление вкладки не прочитано: %s", exc)
        return "", ""


def _lane_from_page(page, search: SearchConfig, index: int):
    """Имя лейна из фильтров на самой странице.

    Emerge и Arrive не выносят фильтры в адрес: узнать, какое это направление,
    можно только прочитав поля поиска в окне.
    """
    selectors = search.lane_name_selectors
    if not selectors:
        return None

    def text(name: str) -> str:
        selector = selectors.get(name)
        if not selector:
            return ""
        try:
            locator = page.locator(selector).first
            if locator.count() == 0:
                return ""
            return clean(locator.inner_text(timeout=3_000))
        except Exception as exc:  # noqa: BLE001 — имя не критично
            LOG.debug("Имя лейна по %r не прочитано: %s", selector, exc)
            return ""

    origin, destination = text("origin"), text("destination")
    if origin or destination:
        return Lane(name=f"{origin or '?'} → {destination or '?'}")
    return None


def _page_places(page, search: SearchConfig) -> tuple[str, str]:
    """Откуда и куда, как это показано в полях поиска на странице."""
    lane = _lane_from_page(page, search, 0)
    if not lane:
        return "", ""
    parts = lane.name.split(" → ")
    return (parts[0].strip(), parts[1].strip() if len(parts) > 1 else "")


def _lane_for_page(page, search: SearchConfig):
    """Лейн из конфига, которому соответствует вкладка."""
    signature = lane_signature(page.url or "", search.lane_keys)
    for lane in search.lanes:
        if lane.url and lane_signature(lane.url, search.lane_keys) == signature:
            return lane
    return None


def _only_configured_lanes(pages: list, search: SearchConfig) -> list:
    """Оставляет вкладки, которые соответствуют лейнам из search.json.

    Иначе в Telegram попали бы грузы из любого поиска, случайно открытого в этом
    же браузере, — а нужны только заданные направления.
    """
    wanted = {lane_signature(lane.url, search.lane_keys)
              for lane in search.lanes if lane.url}
    if not wanted:
        return pages

    kept = [page for page in pages
            if lane_signature(page.url or "", search.lane_keys) in wanted]
    skipped = len(pages) - len(kept)
    if skipped:
        LOG.info("Пропущено вкладок вне заданных лейнов: %s", skipped)
    return kept


def _remember(config: Config, store: SeenStore, items) -> SeenStore:
    """Дописывает показанное в память и возвращает новый снимок (под `_DELIVERY_LOCK`).

    Снимок неизменяемый: кто запоминает дважды, второй раз пишет в уже обновлённый —
    иначе вторая запись затёрла бы первую.
    """
    if not items:
        return store
    updated = store.remember(items).prune(config.seen_ttl_days)
    with _STORE_LOCK:
        updated.save(config.seen_store_path)
        _STORE[config.seen_store_path] = (_file_stamp(config.seen_store_path), updated)
    return updated


def _start_menu(config: Config, notifier, status_path):
    """Поднимает меню бота, адрес наружу и слушателя команд.

    Меню живёт на этом компьютере, и Telegram сам по себе его не откроет: для
    мини-приложения нужен адрес из интернета. Туннель даёт такой адрес на время
    работы бота.
    """
    inbox = Inbox(notifier)
    commands = BotCommands(inbox=inbox, chat_id=config.telegram_chat_id,
                           search_path=config.search_config_path, status_path=status_path,
                           public_url=config.mini_app_url)
    global _GCHAT
    commands.gchat = _GCHAT = _gchat_poster(config, inbox)
    # Команды — в меню «/» Telegram: их видно, не вспоминая названий.
    register = getattr(notifier, "set_commands", None)
    if callable(register):
        register(MENU_COMMANDS)
    if not config.menu_port:
        LOG.info("Меню выключено (MENU_PORT=0)")
        return None, commands, None

    api = Api(search_path=config.search_config_path, status_path=status_path,
              key=stored_key(status_path.with_name("menu_key.txt")),
              routes_path=config.search_config_path.with_name("routes.json"),
              bot_token=config.telegram_token, chat_id=config.telegram_chat_id)
    menu = MenuServer(api=api, port=config.menu_port)
    try:
        menu.start()
    except OSError as exc:
        LOG.error("Меню не поднялось на порту %s: %s", config.menu_port, exc)
        return None, commands, None

    commands.menu_url = menu.menu_url
    tunnel = _tunnel_keeper(config, menu, notifier)
    outside = config.mini_app_url or (tunnel.ensure() if tunnel else "")
    # Страница меню на Vercel, если есть токен: данные она берёт через Cloudflare.
    outside = _vercel_page(config, tunnel, notifier, status_path) or outside
    if outside:
        commands.public_url = outside.rstrip("/") + "/?key=" + api.key
        _set_menu_button(notifier, commands.public_url)
    elif tunnel is not None:
        # Прошлый адрес умер вместе с прошлым запуском: пусть кнопка исчезнет,
        # чем ведёт в никуда. Вернём её, как только адрес появится.
        dropper = getattr(notifier, "drop_menu_button", None)
        if callable(dropper):
            dropper()
        LOG.info("Адреса наружу пока нет — попробую ещё раз через несколько минут")

    save_menu(status_path.with_name("menu.json"), menu_url=menu.menu_url,
              public_url=commands.public_url)
    LOG.info("Меню бота: %s", menu.menu_url)
    if commands.public_url:
        LOG.info("Меню в Telegram: %s", commands.public_url)
    LOG.info("В чате: /menu, /status, /lanes, /add ссылка")
    return menu, commands, tunnel


def _watch_tunnel(tunnel, commands, notifier, *, key: str, menu_path) -> None:
    """Держит адрес наружу: поднимает, если его нет, и обновляет кнопку меню.

    Бесплатный туннель могут не дать сразу — тогда бот пробует снова, и кнопка
    появляется, как только адрес выдан.
    """
    if tunnel is None:
        return

    was = tunnel.address
    address = tunnel.ensure()
    if not address or address == was:
        return

    commands.public_url = address.rstrip("/") + "/?key=" + key
    _set_menu_button(notifier, commands.public_url)
    if menu_path is not None:
        save_menu(menu_path, menu_url=commands.menu_url, public_url=commands.public_url)
    LOG.info("Меню в Telegram: %s", commands.public_url)


# Очередь отправок в G-chat этого запуска — ей цикл отдаёт грузы для автоотправки.
_GCHAT: GChatPoster | None = None


def _gchat_details(load: Load) -> dict:
    """Что можно вставить в текст для G-chat: ссылку на груз, маршрут, ставку."""
    places = [DEADHEAD_IN_TEXT.sub("", clean(place)).strip(" ,")
              for place in (load.origin, load.destination)]
    return {"slug": load.source, "link": clean(load.url), "rate": clean(load.rate),
            "route": " → ".join(place for place in places if place),
            "board": clean(load.source_name) or clean(load.source)}


# Что уже ушло само: Telegram не принял груз — он придёт снова, а брокеру второй раз не пишем.
# Ключ — (груз, почему прислан, пометка): вернувшийся груз — другая пометка.
AUTO_REPEAT_SECONDS = 6 * 3600
_AUTO_SENT: dict[tuple[str, str, str], float] = {}


def _ready_for_the_button(load: Load) -> None:
    """Под грузом будет кнопка: ссылка и маршрут — под рукой, чат брокера — наготове."""
    if _GCHAT is None:
        return
    try:
        _GCHAT.remember(load.load_id, _gchat_details(load))
        _GCHAT.warm()
    except Exception as exc:  # noqa: BLE001 — уведомление важнее: чат откроется по нажатию
        LOG.debug("G-chat: к нажатию не подготовился: %s", exc)


def _autosend(load: Load, note: str = "", why: str = "new") -> None:
    """Новый груз — в G-chat без нажатия кнопки. Сбой не трогает опрос."""
    if _GCHAT is None:
        return
    moment = time.monotonic()
    for key in [key for key, at in _AUTO_SENT.items() if moment - at > AUTO_REPEAT_SECONDS]:
        del _AUTO_SENT[key]
    key = (load.key, why, note)
    if key in _AUTO_SENT:
        return
    _AUTO_SENT[key] = moment
    try:
        _GCHAT.submit(load.load_id, slug=load.source, auto=True, details=_gchat_details(load))
    except Exception as exc:  # noqa: BLE001 — G-chat не важнее уведомлений
        LOG.error("Автоотправка G-chat: груз %s не поставлен в очередь: %s", load.load_id, exc)


def _gchat_control(config: Config, inbox):
    """Что окошко расширения может спросить и поменять: состояние и автоотправку."""
    def control(message: dict) -> dict:
        if message.get("type") == "assign":
            # «Этот чат — для Uber»: выбрали в окошке расширения, стоя в самом чате.
            slug = str(message.get("slug") or "").lower()
            url = str(message.get("url") or "") if message.get("on") is True else ""
            update_gchat(config.search_config_path, {"chats": {slug: {"url": url}}})
        if message.get("type") == "autosend":
            on = message.get("on") is True
            channel = str(message.get("channel") or "")
            set_autosend(config.search_config_path, on, channel)
            what = CHANNEL_NAMES.get(channel, "все грузы CH и Echo")
            _say(inbox, f"💬 Автоотправка в G-chat: {what} — " + (
                "включено, такие грузы бот сам пишет в чат." if on
                else "выключено."))
        settings = gchat_settings(config.search_config_path)
        recent = _GCHAT.recent if _GCHAT is not None else []
        return {"autosend": {channel: channel in settings.autosend for channel in CHANNELS},
                "channels": [{"id": channel, "name": CHANNEL_NAMES[channel],
                              "on": channel in settings.autosend} for channel in CHANNELS],
                "chat": settings.url,
                "boards": [slug.upper() for slug in settings.boards],
                "brokers": gchat_brokers(config.search_config_path),
                "text": settings.text_for("номер"), "recent": recent}

    return control


def _gchat_poster(config: Config, inbox) -> GChatPoster | None:
    """Кнопка «В G-chat»: печатает расширение в вашем браузере (или Chrome бота)."""
    settings = lambda: gchat_settings(config.search_config_path)  # noqa: E731
    app_dir = config.search_config_path.parent
    relay = None
    if config.gchat_port:
        relay = ExtensionRelay(
            port=config.gchat_port, key=relay_key(app_dir / "gchat_key.txt"),
            folder=app_dir / "gchat-extension",
            on_first_connect=lambda: _say(inbox, "💬 Расширение Google Chat на связи — "
                                                 "кнопка «В G-chat» пишет в ваш браузер."),
            on_control=_gchat_control(config, inbox),
            on_outdated=lambda _version: _say(
                inbox, "💬 Расширение Google Chat старой версии. Откройте chrome://extensions "
                       "(edge://extensions) и нажмите ↻ «Обновить» на карточке «… → Google Chat» "
                       "— один раз, дальше оно обновляется само."),
        ).start()
        try:
            folder = write_extension(app_dir, port=config.gchat_port,
                                     key=relay_key(app_dir / "gchat_key.txt"))
        except OSError as exc:
            LOG.error("G-chat: папку расширения не записал: %s", exc)
            folder = app_dir / "gchat-extension"
    chrome = ChromeChat(config.cdp_port) if config.cdp_port else None
    if relay is None and chrome is None:
        return None

    def write(url: str, text: str) -> None:
        if settings().via == VIA_BOT_BROWSER and chrome is not None:
            chrome(url, text)
        elif relay is not None:
            relay(url, text)
        else:
            chrome(url, text)

    def setup_hint() -> str:
        if relay is None or settings().via == VIA_BOT_BROWSER:
            return ""
        if relay.connected:
            return "✅ Расширение в вашем браузере на связи."
        return ("Пишет расширение в вашем обычном браузере (Chrome или Edge), где открыт "
                "Google Chat. Поставить один раз: chrome://extensions (edge://extensions) → "
                "«Режим разработчика» → «Загрузить распакованное» → папка\n"
                f"{folder}")

    feed = config.seen_store_path.with_name(FEED_NAME)

    def lookup(slug: str, load_id: str) -> dict:
        """Груз по кнопке: ссылка и маршрут — из ленты отправленного (свежие сверху)."""
        for item in read_feed(feed):
            if item.get("load_id") == load_id and (not slug or item.get("slug") in ("", None, slug)):
                route = " → ".join(DEADHEAD_IN_TEXT.sub("", str(item.get(end) or "")).strip(" ,")
                                   for end in ("origin", "destination"))
                return {"slug": item.get("slug") or "", "link": item.get("url") or "",
                        "rate": item.get("rate") or "", "route": route.strip(" →"),
                        "board": item.get("board") or ""}
        return {}

    def line_of(url: str) -> str:
        """Chrome бота привязан к одному потоку; расширение пишет в разные чаты разом."""
        alone = relay is None or settings().via == VIA_BOT_BROWSER
        return "" if alone else chat_key(url) or url

    keeper = (ChatKeeper(relay, settings, app_dir / GCHAT_STATE_NAME).start()
              if relay is not None else None)
    poster = GChatPoster(settings=settings, tell=lambda text: inbox.send(text), write=write,
                         lookup=lookup, line_of=line_of,
                         mark=lambda message_id, markup: inbox.edit_buttons(message_id, markup),
                         warm=keeper.warm if keeper is not None else None)
    poster.setup_hint = setup_hint
    poster.keeper = keeper
    return poster


def _close_quietly(*things) -> None:
    """Гасит туннель и меню, что бы с ними ни случилось."""
    for thing in things:
        if thing is None:
            continue
        try:
            thing.close()
        except Exception as exc:  # noqa: BLE001 — на выходе это уже не важно
            LOG.debug("Не закрылось: %s", exc)


def _vercel_page(config: Config, tunnel, notifier, status_path) -> str:
    """Выкладывает страницу меню на Vercel. Пусто — Vercel не настроен или не вышло.

    Нужен постоянный адрес Cloudflare: на него Vercel пересылает запросы `/api/...`.
    Без него страницу пришлось бы перевыкладывать при каждой смене туннеля.
    """
    door = getattr(tunnel, "door", None)
    if not config.vercel_token or door is None or not getattr(door, "url", ""):
        return ""
    site = VercelSite(token=config.vercel_token, name=script_name(config.telegram_token),
                      state_path=Path(status_path).with_name("vercel_site.json"))
    try:
        return site.publish(PAGE, door.url)
    except NotifierError as exc:
        LOG.warning("Страница меню на Vercel не выложилась: %s", exc)
        if notifier is not None:
            try:
                notifier.send(f"⚠️ Страница меню на Vercel не выложилась: {exc}\n"
                              "Меню работает по адресу Cloudflare.")
            except Exception as error:  # noqa: BLE001 — не сказали, и ладно
                LOG.debug("Про Vercel не написали: %s", error)
        return ""


def _tunnel_keeper(config: Config, menu, notifier=None):
    """Присмотр за адресом наружу — или None, если он не нужен и не возможен.

    С токеном Cloudflare туннель прячется за постоянным адресом на workers.dev.
    """
    if config.mini_app_url or not config.use_tunnel:
        return None
    if not tunnel_available():
        LOG.info("Туннель не установлен — меню останется на этом компьютере")
        return None

    port = menu._server.server_address[1] if menu._server else config.menu_port
    stop_strays(port)
    keeper = TunnelKeeper(port=port)
    if not config.cloudflare_api_token:
        return keeper
    door = FrontDoor(config.cloudflare_api_token, script_name(config.telegram_token))
    try:
        door.prepare()
    except NotifierError as exc:
        LOG.warning("Постоянный адрес меню не настроился: %s", exc)
        if notifier is not None:
            try:
                notifier.send(f"⚠️ Постоянный адрес меню не настроился: {exc}\n"
                              "Меню пока работает по временному адресу.")
            except Exception as error:  # noqa: BLE001 — не сказали, и ладно
                LOG.debug("Про адрес меню не написали: %s", error)
        return keeper
    return DoorKeeper(keeper, door)


def _set_menu_button(notifier, url: str) -> None:
    """Вешает кнопку меню в Telegram, если клиент это умеет."""
    setter = getattr(notifier, "set_menu_button", None)
    if not callable(setter):
        return
    try:
        setter(url, "Грузы")
    except Exception as exc:  # noqa: BLE001 — без кнопки меню всё равно работает
        LOG.debug("Кнопку меню не поставили: %s", exc)


def run_forever(config: Config, search: SearchConfig, notifier: TelegramNotifier) -> int:
    """Бесконечный опрос. Возвращает код выхода (для systemd)."""
    throttle = AlertThrottle(
        path=config.seen_store_path.with_name("alert_state.json"),
        cooldown_minutes=config.alert_cooldown_minutes,
    )
    status_path = config.seen_store_path.with_name("status.json")
    menu, commands, tunnel = _start_menu(config, notifier, status_path)
    # Чат — в своём потоке: команды и кнопки не ждут конца цикла опроса.
    listener = ChatListener(commands).start() if commands is not None else None
    menu_path = status_path.with_name("menu.json")
    menu_key = menu.api.key if menu is not None else ""

    failures = 0
    empty_polls = 0
    minute_line_at = time.monotonic()
    silence = EmptyWatch(quiet_minutes=config.empty_source_minutes)

    pause_path = status_path.with_name("pause.json")
    # Когда какой сбой последний раз отправляли отчётом — не чаще раза в час.
    reported: dict[str, float] = {}
    # Chrome закрылся или завис — открываем, закрываем зависшее, перезапускаем.
    doctor = BrowserDoctor(config=config, notifier=notifier, sites=lambda: search)
    # Сторож: цикл, идущий дольше 8 минут, обрывается перезапуском Chrome.
    watchdog = CycleWatchdog(on_stuck=doctor.emergency)
    if config.attached:
        watchdog.start()

    while True:
        watchdog.cycle_started()
        try:
            _announce_pause_end(pause_path, notifier)
            search = _current_sites(config, search)
            quiet = is_paused(pause_path)
            # На паузе грузы читаются и запоминаются, но в чат не уходят.
            result = poll_once(config, search, notifier, seed=quiet)
            # Сколько грузов на биржах — по последнему чтению каждой: фоновые биржи
            # дочитываются в своём темпе, и счёт разборов за цикл прыгал бы.
            on_boards = sum((result.by_source or {}).values()) or result.total
            # Цикл идёт раз в 2–3 секунды: обычный — только в подробный журнал,
            # а раз в минуту — строка со счётом чтений по каждой бирже.
            (LOG.info if result.new or result.sent or result.failed else LOG.debug)(
                "Цикл завершён: на биржах %s, новых %s, отправлено %s",
                on_boards, result.new, result.sent,
            )
            if time.monotonic() - minute_line_at >= MINUTE_LINE_SECONDS:
                minute_line_at = time.monotonic()
                LOG.info("%s", READS.line(result.by_source or {}))
            save_status(status_path, total=on_boards, new=result.new, sent=result.sent,
                        failed=result.failed, by_source=result.by_source,
                        reasons=result.reasons, reads=READS.snapshot(),
                        lanes=LANE_STATS.snapshot(), down=SEARCH_WATCH.snapshot(),
                        attention=ATTENTION.snapshot(),
                        next_poll_seconds=config.poll_interval_seconds)
            failures = 0
            doctor.healthy()
            throttle.clear(ALERT_FETCH)
            _watch_boards(notifier, result, config.search_remind_minutes)
            _tell_silent_boards(notifier, throttle, silence, result,
                                config.empty_source_minutes)

            empty_polls = empty_polls + 1 if on_boards == 0 else 0
            if empty_polls == 0:
                throttle.clear(ALERT_EMPTY)
            elif empty_polls >= MAX_CONSECUTIVE_EMPTY_POLLS:
                send_alert(
                    notifier, throttle, ALERT_EMPTY,
                    "Navisphere: выдача пуста подозрительно долго",
                    f"{empty_polls} опросов подряд вернули 0 грузов. Похоже, "
                    "сломались селекторы или портал отдаёт не ту страницу — "
                    "стоит перепроверить search.json.",
                )

        except (BrowserUnavailable, BrowserStuck) as exc:
            # Chrome закрыли или он завис — это лечится, бот продолжает работать.
            failures += 1
            LOG.error("Chrome бота: %s", exc)
            doctor.treat(exc)

        except (SessionExpired, ManualInterventionRequired) as exc:
            # Это тупик, который лечится только человеком. Ретраить бессмысленно.
            LOG.error("Нужен ручной релогин: %s", exc)
            send_alert(
                notifier, throttle, ALERT_RELOGIN,
                "Navisphere: нужен ручной вход",
                f"{exc}\n\nБот остановлен. Войдите на сайт и запустите бота заново.",
            )
            _close_quietly(listener, tunnel, menu)
            return EXIT_MANUAL_ACTION

        except FetchError as exc:
            failures += 1
            LOG.error("Сбой опроса (%s подряд): %s", failures, exc)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                _send_crash_report(notifier, exc, status_path, reported)
                send_alert(
                    notifier, throttle, ALERT_FETCH,
                    "Navisphere: не удаётся получить грузы",
                    f"{failures} неудачных опроса подряд.\nПоследняя ошибка: {exc}",
                )

        except KeyboardInterrupt:
            LOG.info("Остановлено с клавиатуры")
            _close_quietly(listener, tunnel, menu)
            return 0

        except Exception as exc:  # noqa: BLE001 — сервис не должен умирать молча
            failures += 1
            if is_low_memory(exc):
                # Не баг бота: память съела другая программа. Отчёт тут не поможет.
                LOG.error("На компьютере кончилась память (%s подряд): %s", failures, exc)
                drop_driver()
                send_alert(notifier, throttle, ALERT_MEMORY,
                           "На компьютере кончается память", memory_advice())
                watchdog.cycle_finished()
                _wait_between_cycles(next_delay(config, failures), commands)
                continue
            LOG.exception("Непредвиденная ошибка (%s подряд): %s", failures, exc)
            _send_crash_report(notifier, exc, status_path, reported)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                send_alert(
                    notifier, throttle, ALERT_FETCH,
                    "Navisphere: непредвиденная ошибка",
                    str(exc),
                )

        watchdog.cycle_finished()
        _watch_tunnel(tunnel, commands, notifier, key=menu_key,
                      menu_path=menu_path)
        _wait_between_cycles(next_delay(config, failures), commands)


def _tell_silent_boards(notifier, throttle: AlertThrottle, silence: EmptyWatch,
                        result: PollResult, quiet_minutes: int) -> None:
    """Биржа читается, но долго отдаёт ноль — тоже своим сообщением на каждую."""
    for name in silence.update(result.by_source, failed=result.failed):
        sent = send_alert(
            notifier, throttle, f"{ALERT_SILENT}:{name}",
            f"Биржа ничего не отдаёт: {name}",
            silence_message((name,), quiet_minutes),
        )
        if not sent:
            # Сигнал придержан кулдауном — пусть попробует снова, а не пропадёт.
            silence.told.discard(name)


# Отчёт об одном и том же сбое — не чаще раза в час.
CRASH_REPORT_COOLDOWN_SECONDS = 60 * 60


def _send_crash_report(notifier, error: BaseException, status_path, reported: dict) -> None:
    """Серьёзный сбой: файл с ошибкой, состоянием и хвостом журнала — прямо в чат."""
    kind = f"{type(error).__name__}: {str(error)[:80]}"
    if time.time() - reported.get(kind, 0.0) < CRASH_REPORT_COOLDOWN_SECONDS:
        return
    reported[kind] = time.time()
    sender = getattr(notifier, "send_document", None)
    if not callable(sender):
        return
    stamp = time.strftime("%Y%m%d-%H%M")
    try:
        sender(f"navisphere-crash-{stamp}.txt",
               journal.crash_report(error, status_path=status_path),
               caption=f"🛑 Сбой бота: {journal.redact(str(error))[:300]}")
    except Exception as exc:  # noqa: BLE001 — отчёт не ушёл, бот работает дальше
        LOG.debug("Отчёт о сбое не ушёл: %s", exc)


def _current_sites(config: Config, last):
    """search.json перед каждым циклом: правки из меню и /add видны без перезапуска.

    Испорченный файл поиск не останавливает — работаем по последнему целому.
    """
    path = config.search_config_path
    if not path.exists():
        return last
    try:
        return Sites.load(path)
    except (ConfigError, OSError, ValueError) as exc:
        LOG.warning("search.json не читается (%s) — ищу по прежнему списку",
                    str(exc).splitlines()[0][:150])
        return last


def _announce_pause_end(pause_path, notifier) -> None:
    """Пауза на время кончилась сама — снимаем и говорим об этом в чат."""
    if not expired(pause_path):
        return
    resume(pause_path)
    try:
        notifier.send("▶️ Пауза закончилась — снова присылаю новые грузы.")
    except Exception as exc:  # noqa: BLE001 — не сказали, а работать всё равно надо
        LOG.debug("Про конец паузы не написали: %s", exc)


def _wait_between_cycles(seconds: float, commands=None) -> None:
    """Пауза между циклами: в это время бот слушает команды из чата.

    Чат проверяется хотя бы раз, даже если пауза совсем короткая, — иначе
    команда ждала бы следующего цикла без всякой причины.
    """
    deadline = time.monotonic() + seconds
    search_path = getattr(commands, "search_path", None)
    routes = Path(search_path).with_name("routes.json") if search_path else None
    while True:
        # Чат читает свой поток — тогда здесь getUpdates не зовём, иначе HTTP 409.
        if commands is not None and not getattr(commands, "listening", False):
            commands.poll()
        if CODES.ready():
            LOG.info("Пришёл код для входа — начинаю цикл сразу")
            return
        if routes is not None and has_fresh(routes):
            LOG.info("Новый маршрут — начинаю цикл сразу")
            return
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(CHAT_POLL_SECONDS, left))


def next_delay(config: Config, failures: int) -> float:
    """Интервал + джиттер; при сбоях — экспоненциальный откат (до 30 минут)."""
    base = config.poll_interval_seconds * (2 ** min(failures, 3) if failures else 1)
    jitter = random.uniform(0, config.poll_jitter_seconds) if config.poll_jitter_seconds else 0
    return min(base + jitter, 1800)
