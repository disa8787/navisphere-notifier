"""Uber Freight: выдача запросом самого сайта, а не разбором таблицы.

Страница поиска Uber ищет только по кнопке, а после нового поиска оставляет в
таблице строки прошлого — чтение разметки было медленным (секунды на вкладку) и
хрупким. Та же страница берёт выдачу запросом `getSearchOnDemandOffersPage`, и в
ответе есть всё сразу: склады, время записи, груз, места, вес, подсыл.

Запрос отправляется из открытой вкладки Uber: браузер сам подставляет её куки,
бот их не видит и никуда не копирует. Фильтры берутся из ссылки лейна — той же,
что открывается во вкладке, поэтому вкладка и уведомления показывают одно и то же.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qs, urlsplit

from .arrive import _money, _number
from .errors import FetchError, RateLimited, SessionExpired
from .loads import Load
from .search_config import Lane
from .timewindow import window

try:  # в Windows часовые пояса живут в пакете tzdata — он едет вместе с exe
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover — Python без zoneinfo
    ZoneInfo = None  # type: ignore[assignment]

LOG = logging.getLogger(__name__)

API_URL = "https://www.uber.com/freight/carriers/fleet/api/"
OFFER_URL = "https://www.uber.com/freight/carriers/fleet/offer-details/"
SEARCH = "getSearchOnDemandOffersPage"
CARRIER = "getCarrierInfo"
LOCALE = "?localeCode=en-US"
# Сайт сам ищет на два месяца вперёд — так же и мы.
SEARCH_DAYS = 61
PAGE_SIZE = 1000
DAY_MS = 86_400_000
# Метка, без которой сервер отвечает «Missing csrf token»; сама страница шлёт её же.
CSRF_MARK = "x"
STATE_ONLY = re.compile(r"^[A-Z]{2}, United States$")

# Сервер Uber иногда отвечает на один запрос «An unknown error occurred» (500) и со
# второго раза отвечает нормально — переспрашиваем один раз, чуть погодя.
RETRY_PAUSE_SECONDS = 0.5


class UberHiccup(FetchError):
    """Сервер Uber споткнулся на одном запросе — обычно проходит со второго раза."""


class SlowLane(FetchError):
    """Направление отстало от остальных: не ждём его, а спросим в следующий раз."""


# Запрос из вкладки с пределом по времени: молчащий сервер не держит цикл вечно.
FETCH_TIMEOUT_MS = 30_000
FETCH_JS = """async ([url, body, csrf, timeoutMs]) => {
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      method: 'POST', credentials: 'include', signal: stop.signal,
      headers: {'content-type': 'application/json', 'x-csrf-token': csrf},
      body: JSON.stringify(body),
    });
    return [response.status, await response.text()];
  } catch (error) {
    return [0, String(error && error.name || error)];
  } finally {
    clearTimeout(timer);
  }
}"""

# Как склад принимает машину — по-человечески.
PICKUP_TYPES = {
    "APPOINTMENT": "по записи",
    "FIRST_COME_FIRST_SERVE": "живая очередь (FCFS)",
    "NOTICE": "по уведомлению",
}
# В чём везут: «1,912 мест», «26 паллет».
PACKAGING = {
    "PALLET": "паллет", "PIECE": "мест", "CASE": "коробок", "CARTON": "коробок",
    "BOX": "коробок", "ROLL": "рулонов", "BAG": "мешков", "TOTE": "контейнеров",
}


# ------------------------------------------------------------------ запросы

def page_post(page, api_url: str, method: str, body: Mapping[str, Any]) -> dict:
    """POST к API Uber из вкладки сайта: куки подставляет браузер."""
    if "uber.com/freight" not in (getattr(page, "url", "") or ""):
        raise SessionExpired("Uber: вкладка на странице входа — войдите в Uber Freight")
    url = api_url.rstrip("/") + "/" + method + LOCALE
    try:
        status, text = page.evaluate(FETCH_JS, [url, dict(body), CSRF_MARK, FETCH_TIMEOUT_MS])
    except Exception as exc:  # noqa: BLE001 — вкладка ушла на вход или закрылась
        raise FetchError(f"Uber {method}: запрос из вкладки не прошёл: "
                         f"{str(exc).splitlines()[0][:150]}") from exc
    return _answer(method, status, text)


def _answer(method: str, status: int, text: str) -> dict:
    """Ответ сервера Uber → данные; всё остальное — понятная ошибка."""
    if status == 0:
        raise FetchError(f"Uber {method}: сервер не ответил за {FETCH_TIMEOUT_MS // 1000} с "
                         f"({str(text)[:80]})")
    if status in (401, 403):
        raise SessionExpired(f"Uber {method}: сайт не пускает (HTTP {status}) — войдите заново")
    if status == 429:
        raise RateLimited(f"Uber {method}: сайт просит реже (HTTP 429)")
    if status in (502, 503, 504, 520, 521, 522, 523, 524):
        raise RateLimited(f"Uber {method}: сайт перегружен (HTTP {status})", status=status)
    if status == 500:
        raise UberHiccup(f"Uber {method}: ошибка сервера Uber (HTTP 500): {str(text)[:120]}")
    if status != 200:
        raise FetchError(f"Uber {method}: HTTP {status}: {str(text)[:200]}")
    try:
        answer = json.loads(text)
    except ValueError as exc:
        raise FetchError(f"Uber {method}: ответ не JSON") from exc
    if answer.get("status") not in (None, "success"):
        data = answer.get("data") if isinstance(answer.get("data"), dict) else {}
        message = str(data.get("message") or "").strip()
        code = str(data.get("code") or "").strip()
        if code == "500" or "unknown error" in message.lower():
            raise UberHiccup(f"Uber {method}: сервер Uber ответил ошибкой {code or '500'} "
                             f"«{message or 'без пояснений'}»")
        raise FetchError(f"Uber {method}: {message or str(answer)[:200]}"
                         + (f" (код {code})" if code else ""))
    return answer


def fetch_uber_loads(post: Callable[[str, dict], dict], lanes: Sequence[Lane], *,
                     now_ms: int | None = None, carrier: str = "",
                     post_many: Callable[..., list] | None = None,
                     broken: set | None = None,
                     on_lane: Callable[[Lane, list[Load]], None] | None = None) -> list[Load]:
    """Грузы всех лейнов. `post(method, body)` — запрос к API из вкладки.

    :param carrier: номер перевозчика, если уже известен: он не меняется, и
        спрашивать его каждый цикл незачем.
    :param post_many: запросы всех направлений разом (`uber_tab.page_post_many`); без него — по
        одному.
    :param broken: сюда — направления, которые не прочитались (остальные дошли).
    :param on_lane: грузы направления, как только оно ответило, — пока остальные ещё в пути.
    """
    carrier = carrier or uber_carrier(post)
    moment = int(time.time() * 1000) if now_ms is None else now_ms
    wanted = []
    for lane in lanes:
        if not lane.url:
            LOG.warning("Uber: у лейна «%s» нет ссылки поиска — пропускаю", lane.name)
            continue
        wanted.append((lane, body_from_url(lane.url, carrier=carrier, now_ms=moment)))
    bodies = [body for _lane, body in wanted]
    parsed: dict[int, list[Load]] = {}

    def came(index: int, answer, more: bool) -> None:
        if isinstance(answer, Exception):
            return
        lane = wanted[index][0]
        parsed[index] = _loads_of(lane, answer)
        if not more:
            return                  # ждать больше некого — всё уйдёт общим разбором
        try:
            on_lane(lane, parsed[index])
        except Exception as exc:  # noqa: BLE001 — не ушло сразу, уйдёт с общим разбором
            LOG.warning("Uber: «%s» сразу не отправилось: %s", lane.name, type(exc).__name__)

    if post_many is not None and on_lane is not None and bodies:
        answers = list(post_many(SEARCH, bodies, names=[lane.name for lane, _body in wanted],
                                 on_answer=came))
    else:
        answers = _search_all(post, post_many, bodies)
    shaky = [index for index, answer in enumerate(answers) if isinstance(answer, UberHiccup)]
    if shaky:
        time.sleep(RETRY_PAUSE_SECONDS)
        again = dict(zip(shaky, _search_all(post, post_many, [bodies[i] for i in shaky])))
        answers = [again.get(index, answer) for index, answer in enumerate(answers)]
    _unread_board(answers)
    collected: list[Load] = []
    for index, ((lane, _body), answer) in enumerate(zip(wanted, answers)):
        if isinstance(answer, Exception):
            # Про грузы этого направления ничего не известно — их «пропавшими» не считаем.
            (LOG.info if isinstance(answer, SlowLane) else LOG.error)(
                "Uber: направление «%s» не прочиталось: %s", lane.name,
                str(answer).splitlines()[0][:200])
            if broken is not None:
                broken.add(lane.name)
            continue
        collected.extend(parsed[index] if index in parsed else _loads_of(lane, answer))
    return collected


def _loads_of(lane: Lane, answer: Mapping[str, Any]) -> list[Load]:
    offers = ((answer.get("data") or {}).get("offers") or [])
    LOG.debug("Лейн «%s»: получено %s груз(ов)", lane.name, len(offers))
    return [load_from_offer(offer, lane) for offer in offers]


def _search_all(post, post_many, bodies: list) -> list:
    """Поиск по всем телам; на месте каждого ответа — данные или ошибка."""
    if not bodies:
        return []
    if post_many is not None:
        return list(post_many(SEARCH, bodies))
    answers: list = []
    for body in bodies:
        try:
            answers.append(post(SEARCH, body))
        except Exception as exc:  # noqa: BLE001 — разберёт `_unread_board`
            answers.append(exc)
    return answers


def _unread_board(answers: list) -> None:
    """Биржа не прочитана целиком: кончился вход, сайт просит реже или не ответило
    ни одно направление. Иначе непрочитанные направления просто пропускаем."""
    problems = [answer for answer in answers if isinstance(answer, Exception)]
    if not problems:
        return
    login = next((problem for problem in problems if isinstance(problem, SessionExpired)), None)
    if login is not None:
        raise login
    limited = [problem for problem in problems if isinstance(problem, RateLimited)]
    if limited and (any(getattr(problem, "status", 429) == 429 for problem in limited)
                    or len(limited) * 2 >= len(answers)):
        raise limited[0]
    if len(problems) == len(answers):
        raise problems[0]


def uber_carrier(post) -> str:
    return _carrier(post)


def _carrier(post) -> str:
    """Чей это аккаунт: без номера перевозчика сервер искать не станет."""
    answer = post(CARRIER, {"carrierUUID": None})
    carrier = (((answer.get("data") or {}).get("carrierInfo") or {}).get("carrierUUID") or "")
    if not carrier:
        raise SessionExpired("Uber: сайт не назвал перевозчика — похоже, вход закончился")
    return str(carrier)


# ------------------------------------------------------------- тело запроса

def body_from_url(url: str, *, carrier: str, now_ms: int) -> dict:
    """Ссылка лейна (как в адресной строке Uber) → тело запроса поиска."""
    params = {key: values[-1] for key, values in parse_qs(urlsplit(url).query).items()}
    # Несколько типов трейлера — через запятую: «VAN,REFRIGERATED» (equipment.py).
    trailers = [part.strip() for part in (params.get("trailerType") or "").upper().split(",")
                if part.strip()]
    found = {
        "sourceFilter": _place_filter(params, "pickup"),
        "destinationFilter": _place_filter(params, "dropoff"),
        "equipmentFilter": {"equipmentTypes": trailers},
        "dateRangeFilter": {"dateStart": now_ms, "dateEnd": now_ms + SEARCH_DAYS * DAY_MS},
        "jobTypeFilter": {"jobTypes": ["SINGLE_LOAD"]},
        "commodityFilter": {"exclusions": [], "minWeight": _int(params.get("weightMin"), 0),
                            "maxWeight": _int(params.get("weightMax"), 0) or None,
                            "weightScale": "POUNDS"},
        "loadProviderFilter": {"loadProviders": []},
    }
    return {"searchJobFilter": found, "rateFilter": None, "ratePerMileFilter": None,
            "sortType": "RELEVANCE", "pageSize": PAGE_SIZE, "carrierUUID": carrier}


def _place_filter(params: Mapping[str, str], side: str) -> dict:
    """Точка лейна: круг вокруг города или целый штат."""
    coord = params.get(f"{side}Coord") or ""
    try:
        latitude, longitude = (float(part) for part in coord.split(","))
    except ValueError as exc:
        raise FetchError(f"Uber: в ссылке лейна нет {side}Coord — пересоздайте лейн "
                         "в меню городами") from exc
    center = {"latitude": latitude, "longitude": longitude}
    text = params.get(f"{side}Location") or ""
    if not params.get(f"{side}City") and STATE_ONLY.match(text):
        return {"type": "locationStateFilter",
                "locationStateFilter": {"centerLocation": center, "locationText": text}}
    radius = _int(params.get(f"{side}Radius"), 100)
    return {"type": "locationRadiusFilter", "locationRadiusFilter": {
        "centerLocation": center, "context": "TEXT_SEARCH", "radius": radius,
        "locationRadius": {"distance": radius, "unit": "MILES"}, "locationText": text}}


def _int(value: Any, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------- разбор груза

def load_from_offer(offer: Mapping[str, Any], lane: Lane) -> Load:
    """Предложение Uber → наш груз."""
    segments = list(offer.get("segments") or [{}])
    segment = segments[0]
    stops = list(segment.get("waypoints") or [])
    first = stops[0] if stops else {}
    last = stops[-1] if stops else {}
    shown = segment.get("formattedMeasurements") or {}
    biddable = bool(offer.get("isBiddable"))
    cents = (offer.get("totalPrice") or {}).get("cents")
    requirements = _appointments(first, last)
    if len(segments) > 1:
        requirements = " · ".join(part for part in (requirements,
                                                    f"связка из {len(segments)} грузов") if part)
    return Load(
        load_id=str(segment.get("jobID") or offer.get("offerUUID") or ""),
        origin=_place(first.get("locationText"), shown.get("deadHead")),
        destination=_place(last.get("locationText"), shown.get("dropOffDeadhead")),
        pickup_date=_when(first.get("appointStartTime"), first.get("appointEndTime")),
        delivery_date=_when(last.get("appointStartTime"), last.get("appointEndTime")),
        equipment=str(segment.get("trailerType") or ""),
        miles=_number((segment.get("totalDistance") or {}).get("distance")),
        weight=_number((segment.get("weight") or {}).get("weight")),
        stops=str(sum(len(part.get("waypoints") or []) for part in segments) or ""),
        rate=_money(round(cents / 100)) if cents else "",
        rate_per_mile=str((offer.get("formattedOfferMeasurements") or {})
                          .get("ratePerDistance") or shown.get("ratePerDistance") or ""),
        booking="Book Now" + (" · можно предложить свою ставку" if biddable else ""),
        commodity=_commodity(first),
        pallets=_packages(first),
        load_type=str(segment.get("mode") or ""),
        requirements=requirements,
        shipper=_shipper(first),
        lane=lane.name,
        url=OFFER_URL + str(offer.get("offerUUID") or "") if offer.get("offerUUID") else "",
        raw=dict(offer),
    )


def _place(name: Any, deadhead: Any) -> str:
    """«De Witt, IA (176 mi)» — подсыл в скобках, как у остальных бирж."""
    text = " ".join(str(name or "").split())
    miles = re.sub(r"\D", "", str(deadhead or ""))
    return f"{text} ({miles} mi)" if text and miles else text


def _when(start: Any, end: Any) -> str:
    """«Thu Oct 15, 11:00» по времени склада; открытое окно — «08:00–15:00»."""
    return window(_local(start), _local(end))


def _local(moment: Any) -> datetime | None:
    data = moment if isinstance(moment, Mapping) else {}
    raw = str(data.get("epoch") or "").strip()
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    zone = str(data.get("timeZone") or "")
    if zone and ZoneInfo is not None:
        try:
            return value.astimezone(ZoneInfo(zone))
        except Exception:  # noqa: BLE001 — неизвестный пояс: оставим время как есть
            LOG.debug("Неизвестный часовой пояс %s", zone)
    return value


def _orders(stop: Mapping[str, Any]) -> list[dict]:
    """Заказы, которые забирают на этой точке."""
    return [((task.get("purchaseOrderTaskV2") or {}).get("purchaseOrder") or {})
            for task in stop.get("tasks") or []]


def _commodity(stop: Mapping[str, Any]) -> str:
    names: list[str] = []
    for order in _orders(stop):
        for item in order.get("items") or []:
            name = " ".join(str(item.get("name") or "").split())
            if name and name not in names:
                names.append(name)
    return ", ".join(names)


def _packages(stop: Mapping[str, Any]) -> str:
    """«1,912 мест» / «26 паллет»: в чём и сколько."""
    totals: dict[str, int] = {}
    for order in _orders(stop):
        count = order.get("packageCount")
        if not count:
            continue
        word = PACKAGING.get(str(order.get("packaging") or "").upper(), "мест")
        totals[word] = totals.get(word, 0) + int(count)
    return ", ".join(f"{count:,} {word}" for word, count in totals.items())


def _shipper(stop: Mapping[str, Any]) -> str:
    facility = stop.get("businessFacility") or {}
    return str((facility.get("business") or {}).get("name")
               or (facility.get("facilityProfile") or {}).get("name") or "")


def _appointments(first: Mapping[str, Any], last: Mapping[str, Any]) -> str:
    """«забор по записи · доставка живая очередь (FCFS)»."""
    parts = []
    for label, stop in (("забор", first), ("доставка", last)):
        kind = str((stop.get("businessFacility") or {}).get("pickupType") or "")
        if kind:
            parts.append(f"{label} {PICKUP_TYPES.get(kind, kind.lower())}")
    return " · ".join(parts)
