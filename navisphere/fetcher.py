"""Получение списка грузов: либо JSON-эндпоинт, либо разбор DOM."""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Any, Mapping, Sequence
from urllib.parse import parse_qs, urlsplit, urlunsplit

from playwright.sync_api import BrowserContext, Page, TimeoutError as PWTimeout

from .errors import FetchError
from dataclasses import replace

from .distance import keep_near_lane, lane_miles  # noqa: F401 — общий фильтр
from .loads import KIND_LABELS, Load, clean, dig, from_record
from .search_config import MODE_API, Lane, SearchConfig

LOG = logging.getLogger(__name__)

ROWS_TIMEOUT_MS = 20_000
# Выдача дорисовывается порциями: читать сразу после появления первой строки
# значит поймать 5 грузов вместо 50. Ждём, пока их число перестанет расти.
SETTLE_TIMEOUT_MS = 15_000
SETTLE_STEP_MS = 700
# Кнопка поиска может быть занята перерисовкой — ждать её долго незачем.
SEARCH_CLICK_TIMEOUT_MS = 5_000
# Раскрытие карточки груза — дольше ждать незачем.
CARD_CLICK_TIMEOUT_MS = 8_000
# Сколько карточек открывать за один цикл максимум.
DEFAULT_CARD_LIMIT = 15
# Сколько дать вкладке «проснуться» после вывода на передний план.
FOCUS_SETTLE_MS = 800

# Портал подмешивает в разметку подписи для скринридеров (.sr-only): в тексте
# они превращаются в мусор вроде «Pickup Date 09/14/2026». Забираем поля одним
# проходом внутри страницы, выбрасывая такие подписи.
ROW_EXTRACT_JS = r"""
({ rowSel, fields, linkSel, excludeSel, innermost }) => {
  const HIDDEN = /(^|\s)(sr-only|visually-hidden)(\s|$)/;
  const textOf = (el) => {
    if (!el) return '';
    const parts = [];
    const walk = (node) => {
      if (node.nodeType === 3) { parts.push(node.nodeValue); return; }
      if (node.nodeType !== 1) return;
      if (HIDDEN.test(node.getAttribute('class') || '')) return;
      for (const child of node.childNodes) walk(child);
    };
    walk(el);
    // join через пробел склеивает узлы: убираем пробел перед знаками препинания
    return parts.join(' ').replace(/\s+/g, ' ').replace(/\s+([,.;:])/g, '$1').trim();
  };
  let rows = [...document.querySelectorAll(rowSel)]
    .filter((row) => !excludeSel || !row.closest(excludeSel));
  if (innermost) {
    // Карточка и все её обёртки подходят под селектор — нужна самая внутренняя.
    rows = rows.filter((row) => !rows.some((other) => other !== row && row.contains(other)));
  }
  return rows.map((row) => {
    const out = {};
    for (const name of Object.keys(fields)) {
      const spec = fields[name];
      if (!spec) { out[name] = ''; continue; }
      // «селектор@атрибут» — значение атрибута, «@атрибут» — атрибут самой строки.
      // «a || b» — пробуем по очереди, берём первое непустое.
      const variants = spec.split('||').map((part) => part.trim()).filter(Boolean);
      if (variants.length > 1) {
        let picked = '';
        for (const variant of variants) {
          const value = textOf(row.querySelector(variant));
          if (value && !/^[\s\-–—]+$/.test(value)) { picked = value; break; }
        }
        out[name] = picked;
        continue;
      }
      const at = spec.lastIndexOf('@');
      if (at >= 0) {
        const selector = spec.slice(0, at);
        const attr = spec.slice(at + 1);
        const target = selector ? row.querySelector(selector) : row;
        out[name] = target ? (target.getAttribute(attr) || '') : '';
      } else {
        out[name] = textOf(row.querySelector(spec));
      }
    }
    if (linkSel && !out.url) {
      const link = row.querySelector(linkSel);
      out.url = link && link.href ? link.href : '';
    }
    return out;
  });
}
"""


def safe_url(url: str) -> str:
    """URL без query и фрагмента: тексты ошибок уходят в лог и в Telegram."""
    parts = urlsplit(url)
    trimmed = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return trimmed + ("?…" if parts.query else "")


def _clean_place(value: str) -> str:
    """«Mundelein, IL, United States» → «Mundelein, IL»."""
    parts = [part.strip() for part in value.split(",") if part.strip()]
    parts = [part for part in parts
             if part.lower() not in {"united states", "usa", "us"}]
    return ", ".join(parts[:2])


def _place(params: Mapping[str, list[str]], names: Sequence[str],
           extra_names: Sequence[str]) -> str:
    """Первое непустое значение из списка параметров, плюс штат, если он отдельно."""
    value = ""
    for name in names:
        candidate = (params.get(name) or [""])[0].strip()
        if candidate:
            value = _clean_place(candidate)
            break
    if not value:
        return ""

    for name in extra_names:
        extra = (params.get(name) or [""])[0].strip()
        if extra and extra.lower() not in value.lower():
            return f"{value}, {extra}"
    return value


def lane_places(url: str, keys) -> tuple[str, str]:
    """Откуда и куда, как их кодирует конкретный сайт."""
    params = parse_qs(urlsplit(url).query)
    return (
        _place(params, keys.origin, keys.origin_extra),
        _place(params, keys.destination, keys.destination_extra),
    )


def lane_signature(url: str, keys=None) -> tuple[str, ...]:
    """Подпись лейна — по городам из URL: так вкладка узнаётся среди открытых."""
    if keys is None:
        from .search_config import LaneKeys  # noqa: PLC0415 — избегаем цикла импортов

        keys = LaneKeys()
    origin, destination = lane_places(url, keys)
    return (origin.lower(), destination.lower())


def lane_from_url(url: str, fallback: str, keys=None) -> Lane:
    """Имя лейна из фильтров в URL: «Mundelein, IL → Dallas, TX».

    Когда вкладок несколько, человеку важно видеть, из какого поиска пришёл груз.
    """
    if keys is None:
        from .search_config import LaneKeys  # noqa: PLC0415

        keys = LaneKeys()
    origin, destination = lane_places(url, keys)
    if origin and destination:
        return Lane(name=f"{origin} → {destination}", url=url)
    if origin:
        return Lane(name=f"{origin} → куда угодно", url=url)
    if destination:
        return Lane(name=f"куда угодно → {destination}", url=url)
    return Lane(name=fallback, url=url)


def fetch_loads(
    page: Page,
    context: BrowserContext,
    search: SearchConfig,
    *,
    navigate: bool = True,
    lane: Lane | None = None,
    kinds: frozenset[str] | None = None,
    needs_detail=None,
) -> list[Load]:
    """Собирает грузы по всем лейнам. Ошибка одного лейна не рушит остальные.

    :param navigate: False — не трогать вкладку пользователя: читаем ту выдачу,
        которую он уже открыл и настроил сам (режим BROWSER_MODE=attach).
    :param kinds: какие способы бронирования оставить (contact/online); None — все.
    """
    if not navigate and search.mode != MODE_API:
        return _read_open_page(page, search, lane, kinds, needs_detail)

    collected: list[Load] = []
    failures: list[str] = []

    for lane in search.lanes:
        try:
            lane_loads = (
                _fetch_lane_api(context, search, lane)
                if search.mode == MODE_API
                else _fetch_lane_dom(page, search, lane)
            )
        except (PWTimeout, FetchError) as exc:
            LOG.error("Лейн %s: ошибка получения грузов: %s", lane.name, exc)
            failures.append(f"{lane.name}: {exc}")
            continue

        LOG.info("Лейн %s: найдено %s груз(ов)", lane.name, len(lane_loads))
        collected.extend(lane_loads)

    if failures and not collected:
        raise FetchError("; ".join(failures))
    return collected


# --------------------------------------------------------------------------- API


def _fetch_lane_api(context: BrowserContext, search: SearchConfig, lane: Lane) -> list[Load]:
    """Дёргает JSON-эндпоинт cookies'ами уже залогиненного контекста."""
    url = lane.url or search.api.url
    body = {**dict(search.api.body), **dict(lane.filters)}
    headers = {"accept": "application/json", **dict(search.api.headers)}

    try:
        if search.api.method == "GET":
            response = context.request.get(url, headers=headers, params=_flatten(body))
        else:
            response = context.request.fetch(
                url, method=search.api.method, headers=headers, data=body
            )
    except Exception as exc:  # noqa: BLE001 — сетевой слой Playwright бросает разное
        raise FetchError(f"запрос к {safe_url(url)} не удался: {exc}") from exc

    if response.status in (401, 403):
        raise FetchError(f"HTTP {response.status}: сессия, похоже, протухла")
    if not response.ok:
        raise FetchError(f"HTTP {response.status} от {safe_url(url)}: {response.text()[:300]}")

    try:
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        raise FetchError(f"ответ {safe_url(url)} — не JSON: {response.text()[:200]}") from exc

    records = _records_from(payload, search.api.records_path)
    return [
        load
        for load in (from_record(item, search.api.field_map, lane.name) for item in records)
        if not load.is_empty()
    ]


def _records_from(payload: Any, records_path: str) -> Sequence[Mapping[str, Any]]:
    data = dig(payload, records_path) if records_path else payload
    if data is None:
        raise FetchError(f"в ответе нет пути records_path={records_path!r}")
    if isinstance(data, Mapping):
        data = [data]
    if not isinstance(data, Sequence):
        raise FetchError(f"records_path={records_path!r} указывает не на список")
    return [item for item in data if isinstance(item, Mapping)]


def _flatten(body: Mapping[str, Any]) -> dict[str, str]:
    """GET-параметры принимают только скаляры.

    Молча отбросить список (например equipment=["Van","Reefer"]) нельзя: поиск
    тихо расширился бы на все типы трейлеров. Лучше громко упасть.
    """
    flat = {}
    for key, value in body.items():
        if not isinstance(value, (str, int, float, bool)):
            raise FetchError(
                f"фильтр {key!r} — {type(value).__name__}, а GET-запрос принимает только "
                "скаляры. Задайте значение строкой или переведите api.method в POST."
            )
        flat[key] = str(value)
    return flat


# --------------------------------------------------------------------------- DOM


def _keep_kinds(loads: list[Load], kinds: frozenset[str] | None, lane: Lane) -> list[Load]:
    """Оставляет грузы нужного типа брони.

    Незнакомый тип не выбрасывается: если портал поменяет разметку, лучше прислать
    груз без метки, чем молча перестать слать вообще всё.
    """
    if not kinds:
        return loads

    kept, skipped, unknown = [], 0, 0
    for load in loads:
        if not load.kind:
            unknown += 1
            kept.append(load)
        elif load.kind in kinds:
            kept.append(load)
        else:
            skipped += 1

    if skipped:
        wanted = ", ".join(KIND_LABELS.get(kind, kind) for kind in sorted(kinds))
        LOG.info("Лейн «%s»: отсеяно %s груз(ов) не из «%s»", lane.name, skipped, wanted)
    if unknown:
        LOG.warning("Лейн «%s»: у %s груз(ов) не распознан тип брони — отправлю как есть",
                    lane.name, unknown)
    return kept


def _read_open_page(page: Page, search: SearchConfig, lane: Lane | None,
                    kinds: frozenset[str] | None = None, needs_detail=None) -> list[Load]:
    """Разбирает выдачу, уже открытую пользователем, ничего не навигируя."""
    if lane is None:
        lane = search.lanes[0] if search.lanes else Lane(name="Мой поиск")
    loads = keep_near_lane(_rows_to_loads(page, search, lane, needs_detail),
                           search.max_lane_miles, lane)
    loads = _keep_kinds(loads, kinds, lane)
    LOG.info("Вкладка «%s»: найдено %s груз(ов)", lane.name, len(loads))
    return loads


def _fetch_lane_dom(page: Page, search: SearchConfig, lane: Lane) -> list[Load]:
    url = lane.url or search.find_loads_url
    LOG.debug("Лейн %s: открываем %s", lane.name, url)
    page.goto(url, wait_until="domcontentloaded")
    return _rows_to_loads(page, search, lane)


def _run_search(page: Page, dom) -> None:
    """Жмёт кнопку поиска, если сайт без этого показывает не ту выдачу."""
    if not dom.search_button:
        return
    try:
        button = page.locator(dom.search_button).first
        # Страница могла ещё не отрисоваться: ждём кнопку, а не проверяем разом.
        button.wait_for(state="visible", timeout=ROWS_TIMEOUT_MS)
        if not button.is_enabled():
            # Emerge гасит SEARCH, пока фильтры не меняли: выдача и так свежая.
            LOG.debug("Кнопка поиска неактивна — читаю, что показано")
            return
        button.click(timeout=SEARCH_CLICK_TIMEOUT_MS)
        page.wait_for_timeout(dom.search_wait_ms)
    except Exception as exc:  # noqa: BLE001 — не смогли нажать, читаем что есть
        LOG.warning("Не удалось запустить поиск на странице: %s", exc)


def _rows_to_loads(page: Page, search: SearchConfig, lane: Lane,
                   needs_detail=None) -> list[Load]:
    url = page.url
    dom = search.dom
    _run_search(page, dom)
    if dom.ready_selector:
        try:
            # state="attached": пустой контейнер выдачи не имеет размеров и
            # никогда не станет "visible" — ждать видимости здесь неверно.
            page.wait_for_selector(
                dom.ready_selector, timeout=ROWS_TIMEOUT_MS, state="attached"
            )
        except PWTimeout as exc:
            raise FetchError(
                f"не дождались {dom.ready_selector!r} на {safe_url(url)}"
            ) from exc

    if dom.empty_selector and _visible(page, dom.empty_selector):
        return []

    try:
        page.wait_for_selector(dom.row_selector, timeout=ROWS_TIMEOUT_MS, state="attached")
    except PWTimeout:
        # Пустая выдача — нормальная ситуация, а не сбой.
        LOG.info("Лейн %s: строк результата нет", lane.name)
        return []

    collected: list[Load] = []
    max_pages = int(dom.pagination.get("max_pages") or 1) if dom.pagination else 1

    for number in range(1, max(1, max_pages) + 1):
        expected = _wait_for_expected_rows(page, dom)
        if expected == 0 and number == 1:
            # Страница говорит «0 грузов», а строки в DOM — от прошлого поиска.
            LOG.info("Лейн «%s»: поиск вернул 0 грузов", lane.name)
            return []

        collected.extend(_extract_rows(page, dom, lane, needs_detail))
        if number >= max_pages or not _go_to_next_page(page, dom):
            break
        LOG.info("Лейн «%s»: страница %s", lane.name, number + 1)

    _back_to_first_page(page, dom)
    return collected


def _extract_rows(page: Page, dom, lane: Lane, needs_detail) -> list[Load]:
    """Разбирает строки, которые сейчас на экране."""
    records = page.evaluate(
        ROW_EXTRACT_JS,
        {
            "rowSel": dom.row_selector,
            "fields": dict(dom.field_selectors),
            "linkSel": dom.link_selector,
            "excludeSel": dom.exclude_within,
            "innermost": dom.row_innermost,
        },
    )
    loads = [_record_to_load(record, lane) for record in records]
    loads = [load for load in loads if not load.is_empty()]
    if dom.expand and needs_detail is not None:
        loads = _expand_details(page, dom, loads, needs_detail)
    return loads


def _go_to_next_page(page: Page, dom) -> bool:
    """Переходит на следующую страницу выдачи. False — страниц больше нет."""
    selector = str(dom.pagination.get("next") or "") if dom.pagination else ""
    if not selector:
        return False
    try:
        button = page.locator(selector).first
        if button.count() == 0 or not button.is_enabled():
            return False
        button.click(timeout=SEARCH_CLICK_TIMEOUT_MS)
        page.wait_for_timeout(int(dom.pagination.get("wait_ms") or 3_000))
        return True
    except Exception as exc:  # noqa: BLE001 — не пролистали, читаем что есть
        LOG.debug("Листание не удалось: %s", str(exc).splitlines()[0][:100])
        return False


def _back_to_first_page(page: Page, dom) -> None:
    """Возвращает выдачу на первую страницу — вкладка остаётся как была."""
    selector = str(dom.pagination.get("first") or "") if dom.pagination else ""
    if not selector:
        return
    try:
        button = page.locator(selector).first
        if button.count() and button.is_enabled():
            button.click(timeout=SEARCH_CLICK_TIMEOUT_MS)
            page.wait_for_timeout(int(dom.pagination.get("wait_ms") or 3_000))
    except Exception as exc:  # noqa: BLE001
        LOG.debug("Не вернулись на первую страницу: %s", str(exc).splitlines()[0][:100])


COUNT_ROWS_JS = """
({ rowSel, excludeSel, innermost }) => {
  let rows = [...document.querySelectorAll(rowSel)]
    .filter((row) => !excludeSel || !row.closest(excludeSel));
  if (innermost) {
    rows = rows.filter((row) => !rows.some((other) => other !== row && row.contains(other)));
  }
  return rows.length;
}
"""


def _count_rows(page: Page, row_selector: str, exclude_within: str,
                innermost: bool = False) -> int:
    """Сколько строк реально пойдёт в разбор (без обёрток и блоков-исключений)."""
    if not exclude_within and not innermost:
        return page.locator(row_selector).count()
    try:
        return page.evaluate(COUNT_ROWS_JS,
                             {"rowSel": row_selector, "excludeSel": exclude_within,
                              "innermost": innermost})
    except Exception:  # noqa: BLE001 — страница могла перерисовываться
        return 0


def _wait_for_stable_rows(page: Page, row_selector: str, exclude_within: str = "",
                          innermost: bool = False) -> int:
    """Ждёт, пока количество строк перестанет меняться два замера подряд.

    Считаются только нужные строки: сразу после нажатия «Поиск» на странице ещё
    висят рекомендации, и по ним счётчик «устоялся» бы на чужих грузах.
    """
    waited = 0
    previous = -1

    while waited < SETTLE_TIMEOUT_MS:
        current = _count_rows(page, row_selector, exclude_within, innermost)
        if current and current == previous:
            return current
        previous = current
        page.wait_for_timeout(SETTLE_STEP_MS)
        waited += SETTLE_STEP_MS

    LOG.warning("Выдача не устоялась за %sмс, читаю %s строк(и)",
                SETTLE_TIMEOUT_MS, previous)
    return previous


def _expected_count(page: Page, count_selector: str) -> int | None:
    """Сколько грузов страница сама насчитала. None — счётчика нет."""
    if not count_selector:
        return None
    try:
        locator = page.locator(count_selector).first
        if locator.count() == 0:
            return None
        digits = re.search(r"\d+", locator.inner_text(timeout=2_000) or "")
    except Exception as exc:  # noqa: BLE001 — счётчик не критичен
        LOG.debug("Счётчик %r не прочитан: %s", count_selector, exc)
        return None
    return int(digits.group()) if digits else None


def _wait_for_expected_rows(page: Page, dom) -> int | None:
    """Ждёт, пока отрисованных строк станет столько, сколько обещает страница."""
    expected = _expected_count(page, dom.count_selector)
    if expected is None:
        return _wait_for_stable_rows(page, dom.row_selector, dom.exclude_within,
                                     dom.row_innermost)
    if expected == 0:
        # Ждать нечего: строки в DOM — остатки прошлого поиска.
        return 0

    waited = 0
    while waited < SETTLE_TIMEOUT_MS:
        current = _count_rows(page, dom.row_selector, dom.exclude_within, dom.row_innermost)
        if current == expected:
            return expected
        page.wait_for_timeout(SETTLE_STEP_MS)
        waited += SETTLE_STEP_MS
        # Счётчик тоже мог обновиться, пока страница догружалась.
        expected = _expected_count(page, dom.count_selector) or expected

    actual = _count_rows(page, dom.row_selector, dom.exclude_within, dom.row_innermost)
    LOG.warning("Отрисовано строк %s, страница обещает %s — читаю отрисованные",
                actual, expected)
    return actual


PANEL_EXTRACT_JS = r"""
({ panelSel, fields }) => {
  const panel = document.querySelector(panelSel);
  if (!panel) return null;
  const HIDDEN = /(^|\s)(sr-only|visually-hidden)(\s|$)/;
  const textOf = (el) => {
    if (!el) return '';
    const parts = [];
    const walk = (node) => {
      if (node.nodeType === 3) { parts.push(node.nodeValue); return; }
      if (node.nodeType !== 1) return;
      if (HIDDEN.test(node.getAttribute('class') || '')) return;
      for (const child of node.childNodes) walk(child);
    };
    walk(el);
    return parts.join(' ').replace(/\s+/g, ' ').replace(/\s+([,.;:])/g, '$1').trim();
  };
  const out = {};
  for (const name of Object.keys(fields)) {
    // Несколько селекторов через запятую — значения склеиваются.
    const found = [...panel.querySelectorAll(fields[name])].map(textOf).filter(Boolean);
    out[name] = found.join(' · ');
  }
  return out;
}
"""

# Подписи в карточке набраны капсом и попадают в текст значения.
CAPS_LABEL = re.compile(r"^[A-Z][A-Z '/]{2,}\s+(?=\S)")

DASHES_ONLY = re.compile(r"^[\s\-–—]+$")

ID_PREFIX = re.compile(r"^[A-Za-z][A-Za-z-]*-(\d+)$")


def _clean_load_id(value: str) -> str:
    """Номер груза без оформления сайта.

    Uber пишет «# 2049670266», Arrive прячет номер в атрибуте строки как
    «load-row-9609154» — в ключе и в сообщении нужен сам номер.
    """
    cleaned = value.lstrip("#").strip()
    match = ID_PREFIX.match(cleaned)
    return match.group(1) if match else cleaned


def _strip_caps_label(value: str) -> str:
    """«DRIVER REQUIREMENTS Autotracking» → «Autotracking».

    Подпись срезается у каждой части: в одном поле может быть склейка из
    нескольких блоков карточки.
    """
    parts = [CAPS_LABEL.sub("", part).strip() for part in value.split(" · ")]
    return " · ".join(part for part in parts if part)


def _expand_details(page: Page, dom, loads: list[Load],
                    needs_detail) -> list[Load]:
    """Раскрывает строки новых грузов и дочитывает их карточки."""
    settings = dom.expand
    button_sel = str(settings.get("button") or "")
    panel_tpl = str(settings.get("panel") or "")
    row_tpl = str(settings.get("row") or "")
    fields = dict(settings.get("field_selectors") or {})
    if not (button_sel and panel_tpl and fields):
        return loads

    wait_ms = int(settings.get("wait_ms") or 3_000)
    collapse = bool(settings.get("collapse", True))
    # Каждая карточка — пара секунд. При залпе новых грузов цикл иначе растянется
    # на минуты: остальные уйдут без деталей, но уйдут вовремя.
    limit = int(settings.get("max_per_cycle") or DEFAULT_CARD_LIMIT)
    # Arrive раскрывает строку только на вкладке переднего плана: в фоне анимация
    # ящика не идёт, и панель остаётся пустой. Вкладку пользователя возвращаем.
    needs_focus = bool(settings.get("needs_focus"))

    wanted = [load for load in loads if load.load_id and needs_detail(load)][:limit]
    if not wanted:
        return loads

    cards: dict[str, Load] = {}
    with _tab_in_front(page, needs_focus):
        before = _open_pages(page)
        for load in wanted:
            cards[load.load_id] = _read_card(page, load, row_tpl, button_sel, panel_tpl,
                                             fields, wait_ms, collapse)
        _close_spawned(page, before)

    LOG.info("Карточек раскрыто: %s", len(cards))
    return [cards.get(load.load_id, load) if load.load_id else load for load in loads]


def _open_pages(page: Page) -> list:
    try:
        return list(page.context.pages)
    except Exception:  # noqa: BLE001 — контекст закрыт, сравнивать не с чем
        return []


def _close_spawned(page: Page, before: list) -> None:
    """Закрывает вкладки, которые открыла сама карточка.

    У Arrive клик по строке вдобавок открывает страницу груза. Без уборки такие
    вкладки копятся в браузере пользователя десятками. Чужие сайты не трогаем.
    """
    host = urlsplit(getattr(page, "url", "") or "").netloc
    closed = 0
    for other in _open_pages(page):
        if other is page or other in before:
            continue
        if host and urlsplit(getattr(other, "url", "") or "").netloc != host:
            continue
        try:
            other.close()
            closed += 1
        except Exception as exc:  # noqa: BLE001 — не закрылась, и ладно
            LOG.debug("Вкладку карточки не закрыли: %s", str(exc).splitlines()[0][:100])
    if closed:
        LOG.debug("Закрыто вкладок, открытых карточками: %s", closed)


@contextmanager
def _tab_in_front(page: Page, needed: bool):
    """Выводит вкладку вперёд на время чтения карточек и возвращает прежнюю."""
    if not needed:
        yield
        return

    previous = _focused_page(page)
    try:
        page.bring_to_front()
        page.wait_for_timeout(FOCUS_SETTLE_MS)
    except Exception as exc:  # noqa: BLE001 — не вышло вперёд, попробуем как есть
        LOG.debug("Вкладку не удалось вывести вперёд: %s", str(exc).splitlines()[0][:100])
    try:
        yield
    finally:
        if previous is not None and previous is not page:
            try:
                previous.bring_to_front()
            except Exception as exc:  # noqa: BLE001 — вкладку могли закрыть
                LOG.debug("Прежнюю вкладку не вернули: %s", str(exc).splitlines()[0][:100])


def _focused_page(page: Page):
    """Вкладка, на которой человек сейчас работает, — чтобы вернуть её обратно."""
    try:
        pages = list(page.context.pages)
    except Exception:  # noqa: BLE001 — контекст уже закрыт
        return None
    for other in pages:
        if other is page:
            continue
        try:
            if other.evaluate("() => document.hasFocus()"):
                return other
        except Exception:  # noqa: BLE001 — вкладка не отвечает, не она
            continue
    return None


def _read_card(page: Page, load: Load, row_tpl: str, button_sel: str, panel_tpl: str,
               fields: Mapping[str, str], wait_ms: int, collapse: bool) -> Load:
    panel_sel = panel_tpl.format(load_id=load.load_id)
    row_sel = row_tpl.format(load_id=load.load_id) if row_tpl else ""
    try:
        opener = (page.locator(row_sel).first.locator(button_sel).first if row_sel
                  else page.locator(button_sel).first)
        opener.click(timeout=CARD_CLICK_TIMEOUT_MS)
        page.wait_for_selector(panel_sel, timeout=wait_ms, state="attached")
        page.wait_for_timeout(wait_ms)
        values = page.evaluate(PANEL_EXTRACT_JS, {"panelSel": panel_sel, "fields": fields})
        if not any(values.values() if values else ()):
            # Строка могла быть уже раскрыта — тогда первый клик её свернул.
            opener.click(timeout=CARD_CLICK_TIMEOUT_MS)
            page.wait_for_timeout(wait_ms)
            values = page.evaluate(PANEL_EXTRACT_JS, {"panelSel": panel_sel, "fields": fields})
        if collapse:
            opener.click(timeout=CARD_CLICK_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001 — без карточки груз всё равно уйдёт
        LOG.debug("Карточка груза %s не раскрылась: %s",
                  load.load_id, str(exc).splitlines()[0][:100])
        return load

    if not values:
        return load
    known = {name: _strip_caps_label(clean(value))
             for name, value in values.items()
             if name in Load.__dataclass_fields__ and value}
    return replace(load, **known) if known else load


def _trim_link(url: str) -> str:
    """Ссылка на груз без хвоста параметров.

    Uber вешает на ссылку base64-слепок всего поиска — в сообщении это несколько
    экранов мусора, а открывается груз и без него.
    """
    if not url:
        return ""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _record_to_load(record: Mapping[str, Any], lane: Lane) -> Load:
    """Строку из DOM-экстрактора превращает в Load, игнорируя незнакомые ключи."""
    known = {
        name: clean(record.get(name))
        for name in Load.__dataclass_fields__
        if name != "raw"
    }
    known["load_id"] = _clean_load_id(known["load_id"])
    # «- -» на месте ставки означает «цены нет», а не текст.
    known = {name: ("" if DASHES_ONLY.match(value) else value)
             for name, value in known.items()}
    known["url"] = _trim_link(known["url"])
    known["lane"] = lane.name
    return Load(**known, raw=dict(record))


def _visible(page: Page, selector: str) -> bool:
    try:
        return page.locator(selector).first.is_visible(timeout=1_000)
    except Exception:  # noqa: BLE001
        return False


# Старое имя: им пользуются тесты и внешние вызовы.
_keep_near_lane = keep_near_lane
