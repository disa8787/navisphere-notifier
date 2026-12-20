"""Вкладки под направления — для человека, а не для чтения грузов.

Грузы с таких сайтов бот берёт запросом, вкладки ему для этого не нужны. Но
смотреть выдачу и бронировать человек будет руками, поэтому бот держит по
вкладке на каждое направление и доводит их до нужного сохранённого поиска.

Отдельная забота — усыплённые вкладки: Chrome выгружает их из памяти, и для
Playwright они перестают существовать. Такую вкладку бот меняет на свежую,
иначе направление осталось бы без окна, а вкладки копились бы без толку.

Всё здесь — вспомогательное: любая неудача гасится, опрос она не трогает.
"""

from __future__ import annotations

import logging
from typing import Callable

from .search_config import Lane, SearchConfig
from .setup_steps import apply as apply_setup

LOG = logging.getLogger(__name__)


def keep_lane_tabs(context, source: SearchConfig, *, open_tab: Callable[[str], bool],
                   site_tabs: Callable[[], list] | None = None,
                   live_id: Callable | None = None,
                   close_tab: Callable[[str], bool] | None = None) -> None:
    """Держит по вкладке на каждое направление сайта.

    :param open_tab: чем открывать вкладку (через браузер, а не Playwright —
        иначе она закроется вместе с подключением).
    :param site_tabs: id всех вкладок сайта глазами браузера, включая спящие.
    :param live_id: id конкретной живой вкладки — чтобы отличить её от спящей.
    :param close_tab: чем закрыть спящую вкладку.
    """
    if not source.tabs.keep or not source.lanes:
        return

    try:
        live = _live_tabs(context, source)
        free, spare = _spread_lanes(live, source)
        if spare:
            _close_extra(spare, source, live_id, close_tab)
        _replace_sleeping(live, source, free, site_tabs, live_id, close_tab, open_tab)
    except Exception as exc:  # noqa: BLE001 — вкладки это удобство, а не чтение
        LOG.warning("%s: вкладки направлений не разложились: %s",
                    source.name or source.slug, str(exc).splitlines()[0][:150])


def _live_tabs(context, source: SearchConfig) -> list:
    """Вкладки сайта, с которыми Playwright может работать."""
    match = source.url_match or ""
    found = []
    for page in list(getattr(context, "pages", []) or []):
        url = getattr(page, "url", "") or ""
        if url and (not match or match in url):
            found.append(page)
    return found


def _spread_lanes(pages: list, source: SearchConfig) -> tuple[list[Lane], list]:
    """Раскладывает направления по вкладкам.

    Возвращает (направления, которым вкладки не хватило; вкладки, оставшиеся лишними).
    Вкладку можно навести только на направление с шагами настройки (сохранённый поиск);
    городские направления читаются запросом, и вкладка под них не открывается — раньше
    бот открывал под такое направление новую вкладку каждый цикл.
    """
    places = {id(page): _places(page, source) for page in pages}
    free = [lane for lane in source.lanes if lane.setup]
    spare = []

    for page in pages:
        origin, destination = places[id(page)]
        lane = _lane_shown(free, origin, destination)
        if lane is not None:
            free.remove(lane)          # это направление уже на месте
        else:
            spare.append(page)

    unused = []
    for page in spare:
        lane = next((item for item in free if item.setup), None)
        if lane is None:
            unused.append(page)
            continue
        free.remove(lane)
        origin, destination = places[id(page)]
        LOG.info("%s: вкладка «%s → %s» переводится на «%s»",
                 source.name or source.slug, origin or "?", destination or "?", lane.name)
        try:
            apply_setup(page, lane.setup, lane.name)
        except Exception as exc:  # noqa: BLE001 — одна вкладка не должна рушить остальные
            LOG.warning("Вкладку не перевели на «%s»: %s",
                        lane.name, str(exc).splitlines()[0][:120])
    return free, unused


def _close_extra(pages: list, source: SearchConfig, live_id, close_tab) -> None:
    """Закрывает вкладки сайта сверх нужного: каждая лишняя ест память Chrome."""
    if live_id is None or close_tab is None:
        return
    closed = 0
    for page in pages:
        try:
            target = live_id(page)
            if target and close_tab(target):
                closed += 1
        except Exception as exc:  # noqa: BLE001 — не закрылась, и ладно
            LOG.debug("Лишнюю вкладку не закрыли: %s", exc)
    if closed:
        LOG.info("%s: закрыл лишних вкладок: %s", source.name or source.slug, closed)


def _replace_sleeping(live: list, source: SearchConfig, free: list[Lane],
                      site_tabs, live_id, close_tab, open_tab) -> None:
    """Закрывает усыплённые вкладки сайта и открывает вместо них живые."""
    site = source.name or source.slug
    sleeping = _sleeping_ids(live, site_tabs, live_id)

    if sleeping:
        LOG.info("%s: закрываю усыплённых вкладок: %s — с ними всё равно не поработать",
                 site, len(sleeping))
    for target_id in sleeping:
        if close_tab is not None:
            try:
                close_tab(target_id)
            except Exception as exc:  # noqa: BLE001 — не закрылась, откроем всё равно
                LOG.debug("Усыплённую вкладку не закрыли: %s", exc)

    if not free:
        return
    LOG.info("%s: открываю %s вкладок(и) — по одной на направление", site, len(free))
    for _ in free:
        if not open_tab(source.find_loads_url):
            LOG.warning("%s: вкладку открыть не вышло", site)
            return


def _sleeping_ids(live: list, site_tabs, live_id) -> list[str]:
    """Вкладки сайта, которых Playwright не видит: цель в браузере есть, страницы нет."""
    if site_tabs is None:
        return []
    try:
        all_ids = [str(value) for value in site_tabs()]
    except Exception as exc:  # noqa: BLE001 — список вкладок не критичен
        LOG.debug("Список вкладок сайта не получен: %s", exc)
        return []

    awake = set()
    if live_id is not None:
        for page in live:
            try:
                value = live_id(page)
            except Exception as exc:  # noqa: BLE001 — не узнали id, считаем чужой
                LOG.debug("Id вкладки не узнали: %s", exc)
                continue
            if value:
                awake.add(str(value))
    return [value for value in all_ids if value not in awake]


def _lane_shown(lanes: list[Lane], origin: str, destination: str) -> Lane | None:
    for lane in lanes:
        if _matches(lane.expect, origin, destination):
            return lane
    return None


def _matches(expect, origin: str, destination: str) -> bool:
    """Совпадает ли вкладка с ожидаемым направлением."""
    wanted_origin = str((expect or {}).get("origin") or "").lower()
    wanted_destination = str((expect or {}).get("destination") or "").lower()
    if not (wanted_origin or wanted_destination):
        return False
    if wanted_origin and wanted_origin not in origin.lower():
        return False
    if wanted_destination and wanted_destination not in destination.lower():
        return False
    return True


def _places(page, source: SearchConfig) -> tuple[str, str]:
    """Что за направление показывает вкладка — по полям поиска на странице."""
    selectors = source.lane_name_selectors or {}

    def text(name: str) -> str:
        selector = selectors.get(name)
        if not selector:
            return ""
        try:
            locator = page.locator(selector).first
            if not locator.count():
                return ""
            return " ".join(locator.inner_text(timeout=3_000).split())
        except Exception as exc:  # noqa: BLE001 — вкладка не отвечает
            LOG.debug("Направление вкладки не прочиталось: %s", exc)
            return ""

    return text("origin"), text("destination")


def keep_url_tabs(lanes, *, open_tab: Callable[[str], object],
                  open_urls: Callable[[], list], keys=None) -> None:
    """Открывает вкладки тех лейнов-ссылок, которых в браузере ещё нет.

    Сравниваем по городам из адреса, а не по строке целиком: сайт дописывает в
    адрес свои параметры, и точное сравнение плодило бы дубли.
    """
    from .fetcher import lane_signature  # noqa: PLC0415 — fetcher тянет session

    try:
        present = {lane_signature(url or "", keys) for url in open_urls()}
    except Exception as exc:  # noqa: BLE001 — не узнали, что открыто — не трогаем
        LOG.debug("Список вкладок не получен: %s", exc)
        return
    for lane in lanes:
        if lane.url and lane_signature(lane.url, keys) not in present:
            LOG.info("Открываю вкладку направления «%s»", lane.name)
            try:
                open_tab(lane.url)
            except Exception as exc:  # noqa: BLE001 — вкладка — удобство, не чтение
                LOG.debug("Вкладку не открыли: %s", exc)
