"""EchoDrive (Echo Global Logistics): чтение грузов запросом самого сайта.

Страница Available Loads ищет запросом `getOpenBoardLoadsV3` на echodrive-api:
в теле — город, штат и подсыл с каждого конца, даты погрузки и трейлер. Ответ
приходит целиком, без страниц. Цену Book Now страница спрашивает отдельно,
запросом `bookNowPrice` на echodrive-web, — его бот повторяет только для новых
грузов. Бронирует человек сам: ссылка в уведомлении открывает груз на сайте.

Фильтр каждого направления лежит в лейне (`filter`), как у Emerge:
{"origin": {"city": "Dallas", "state": "TX"}, "destination": {"states": ["TX"]},
 "originDeadhead": 250, "destinationDeadhead": 200, "truckType": "Van",
 "truckLength": 53, "days": 30, "hazmat": false}

Фильтры те же, что у остальных бирж: Van, радиус маршрута, без hazmat (как на CH
и Uber), даты — на месяц вперёд (остальные даты не ограничивают, а дальше месяца
Echo грузов не держит). Вес Echo на сервере не фильтрует — до 30 000 lb грузы
отбирают общие правила бота, одинаково для всех бирж.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Mapping, Sequence

from .arrive import _money, _number, _title
from .cards import CardCache
from .errors import FetchError
from .loads import Load
from .places import Place
from .search_config import Lane
from .timewindow import window

LOG = logging.getLogger(__name__)

SEARCH_URL = "https://echodrive-api.echo.com/load/available/getOpenBoardLoadsV3"
PRICE_URL = "https://echodrive-web.echo.com/v1/carriers/{carrier}/loads/bookNowPrice"
BOARD_URL = "https://echodrive.echo.com/carrier/{carrier}/availableLoads"
CARRIER = re.compile(r"/carrier/(\d+)(?:/|$)")

# Пределы самой страницы: подсыл до 500 миль, по умолчанию 150.
DEFAULT_DEADHEAD = 150
MAX_DEADHEAD = 500
DEFAULT_DAYS = 30
MAX_DAYS = 60
PAGE_TAKE = 10              # страница шлёт 10, сервер всё равно отдаёт выдачу целиком
DATE_FORMAT = "%m-%d-%Y"
STOP_TIME = "%m/%d/%Y %H:%M:%S"
# Какие грузы со спецусловиями показывать. Не названный Hazmat Echo отсекает —
# так же, как CH и Uber (hazmat там выключен). Вернуть: "hazmat": true в фильтре.
SPECIAL_SERVICES = ("Team Service", "Temp Control")
HAZMAT = "Hazmat"
ANYWHERE = {"city": "", "state": "", "states": [], "deadhead": 0, "zones": [],
            "postalCode": "", "countryCode": ""}

# Цены меняются: держим их недолго, но и не спрашиваем каждый цикл одно и то же.
PRICE_TTL_SECONDS = 15 * 60
PRICE_BATCH = 50
PRICES = CardCache(ttl_seconds=PRICE_TTL_SECONDS)


# Сколько запросов в минуту Echo держала без отказов (22.11–08.12: 10–18); на 27 и больше сайт
# отзывал вход (22.10). Отсюда — как часто её можно читать.
PROVEN_PER_MINUTE = 16
LEAST_INTERVAL_SECONDS = 10


def proven_interval(lanes: Sequence[Mapping[str, Any]]) -> int:
    """Раз во сколько секунд можно читать эти направления (лейны из search.json), не выходя за
    проверенное число запросов. Несколько типов трейлера — столько же запросов на направление."""
    requests = sum(len(_truck_types(lane.get("filter") or {})) for lane in lanes)
    return max(LEAST_INTERVAL_SECONDS, math.ceil(requests * 60 / PROVEN_PER_MINUTE))


def carrier_of(url: str) -> str:
    """Номер перевозчика из адреса доски: …/carrier/163998/availableLoads → 163998."""
    match = CARRIER.search(str(url or ""))
    return match.group(1) if match else ""


def place_of(place: Place) -> dict:
    """Город в фильтре лейна. Без города — весь штат."""
    if not place.city:
        return {"states": [place.state]}
    return {"city": place.city, "state": place.state}


def search_body(lane_filter: Mapping[str, Any], carrier_id: str, *, today: date) -> dict:
    """Тело запроса поиска — то же, что шлёт страница."""
    days = _bounded(lane_filter.get("days"), DEFAULT_DAYS, 1, MAX_DAYS)
    return {
        "carrierId": str(carrier_id),
        "origin": _where(lane_filter.get("origin"), lane_filter.get("originDeadhead")),
        "destination": _where(lane_filter.get("destination"),
                              lane_filter.get("destinationDeadhead")),
        "pickupDate": [(today + timedelta(days=shift)).strftime(DATE_FORMAT)
                       for shift in range(days)],
        "specialServices": [{"name": name} for name in _services(lane_filter)],
        "start": 0,
        "take": PAGE_TAKE,
        "truckType": str(lane_filter.get("truckType") or "Van"),
        "truckLength": _bounded(lane_filter.get("truckLength"), 53, 1, 60),
        "userId": 0,
        "includeSpecialServices": True,
    }


def fetch_echo_loads(search: Callable[[dict], Any], lanes: Sequence[Lane], *,
                     carrier_id: str, price: Callable[[dict], Any] | None = None,
                     needs_detail: Callable[[Load], bool] | None = None,
                     price_limit: int = 60, today: date | None = None) -> list[Load]:
    """Грузы всех лейнов. `search` и `price` отправляют тело и возвращают ответ."""
    day = today or date.today()
    collected: list[Load] = []
    for lane in lanes:
        if not lane.lane_filter:
            LOG.warning("Echo: у лейна «%s» нет фильтра — пропускаю. Добавьте его "
                        "через меню городами", lane.name)
            continue
        # Echo ищет один тип трейлера за запрос: несколько выбранных — запрос на каждый.
        seen: set[str] = set()
        for truck in _truck_types(lane.lane_filter):
            body = search_body({**lane.lane_filter, "truckType": truck}, carrier_id, today=day)
            data = _board(search(body), lane.name)
            items = [row for row in data["items"] if isinstance(row, Mapping)
                     and str(row.get("loadId") or "") not in seen]
            items = list({str(row.get("loadId") or id(row)): row for row in items}.values())
            seen.update(str(row.get("loadId") or "") for row in items)
            LOG.debug("Лейн «%s» (%s): получено %s груз(ов)", lane.name, truck, len(items))
            loads = [load_from_item(row, lane, carrier_id=carrier_id) for row in items]
            if price is not None:
                quotes = _quotes(price, items, loads, needs_detail, price_limit,
                                 str(data.get("searchFileKey") or ""), carrier_id)
                loads = [load_from_item(row, lane, carrier_id=carrier_id,
                                        quote=quotes.get(str(row.get("loadId"))))
                         for row in items]
            collected.extend(loads)
    return collected


def _truck_types(lane_filter: Mapping[str, Any]) -> list[str]:
    """Типы трейлера лейна: список `truckTypes` (equipment.py) или один `truckType`."""
    several = [str(kind) for kind in lane_filter.get("truckTypes") or [] if str(kind).strip()]
    return several or [str(lane_filter.get("truckType") or "Van")]


def load_from_item(item: Mapping[str, Any], lane: Lane, *, carrier_id: str,
                   quote: Mapping[str, Any] | None = None) -> Load:
    """Строка выдачи Echo → наш груз."""
    stops = [stop for stop in item.get("loadStops") or [] if isinstance(stop, Mapping)]
    first = next((stop for stop in stops if stop.get("stopType") == "Pick"),
                 stops[0] if stops else {})
    last = next((stop for stop in reversed(stops) if stop.get("stopType") == "Drop"),
                stops[-1] if stops else {})
    load_id = str(item.get("loadId") or "").strip()
    rate = _rate(quote)
    return Load(
        load_id=load_id,
        origin=_place(first),
        destination=_place(last),
        pickup_date=_when(first),
        delivery_date=_when(last),
        equipment=_equipment(item.get("equipment")),
        miles=_number(item.get("loadedMiles")),
        weight=_number(item.get("weight")),
        stops=str(len(stops) or ""),
        rate=rate,
        booking=_booking(rate, quote),
        commodity=", ".join(" ".join(str(name).split())
                            for name in item.get("commodity") or [] if name),
        requirements=", ".join(str(service.get("name"))
                               for service in item.get("specialServices") or []
                               if isinstance(service, Mapping) and service.get("name")),
        shipper=_title(first.get("locationName")),
        lane=lane.name,
        url=(BOARD_URL.format(carrier=carrier_id) + f"?loadId={load_id}"
             if carrier_id and load_id else ""),
        raw=dict(item),
    )


# ---------------------------------------------------------------- подробности

def _services(lane_filter: Mapping[str, Any]) -> tuple[str, ...]:
    if lane_filter.get("hazmat"):
        return (HAZMAT, *SPECIAL_SERVICES)
    return SPECIAL_SERVICES


def _board(answer: Any, lane_name: str) -> Mapping[str, Any]:
    """Выдача из ответа поиска. Ответ не того вида — сбой, а не «грузов нет».

    Иначе сломанный поиск выглядел бы пустой доской и бот молчал бы.
    """
    if not isinstance(answer, Mapping):
        raise FetchError(f"Echo: поиск «{lane_name}» ответил не данными, а "
                         f"{type(answer).__name__} — сайт мог поменяться или лежит")
    status = answer.get("status")
    code = status.get("code") if isinstance(status, Mapping) else None
    if code not in (None, 200):
        said = status.get("message") if isinstance(status, Mapping) else ""
        raise FetchError(f"Echo: поиск «{lane_name}» вернул код {code} {said or ''}".strip())
    data = answer.get("data")
    if not isinstance(data, Mapping) or not isinstance(data.get("items"), list):
        raise FetchError(f"Echo: в ответе поиска «{lane_name}» нет списка грузов — "
                         "сайт мог поменять формат")
    return data


def _where(spot: Any, deadhead: Any) -> dict:
    """Один конец поиска: город со штатом, целые штаты или «куда угодно»."""
    spot = spot if isinstance(spot, Mapping) else {}
    city = " ".join(str(spot.get("city") or "").split())
    state = str(spot.get("state") or "").strip().upper()
    states = [str(name).strip().upper() for name in spot.get("states") or [] if name]
    if city and state:
        return {"city": city, "state": state, "states": [],
                "deadhead": _bounded(deadhead, DEFAULT_DEADHEAD, 0, MAX_DEADHEAD),
                "zones": [], "postalCode": "", "countryCode": "US"}
    if states:
        return {**ANYWHERE, "states": states, "countryCode": "US"}
    return dict(ANYWHERE)


def _bounded(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _quotes(price: Callable[[dict], Any], items: Sequence[Mapping[str, Any]],
            loads: Sequence[Load], needs_detail, limit: int, file_key: str,
            carrier_id: str) -> dict[str, Mapping[str, Any]]:
    """Цены Book Now: из памяти, а недостающие — одним запросом на пачку новых грузов."""
    quotes: dict[str, Mapping[str, Any]] = {}
    missing: list[Mapping[str, Any]] = []
    for row, load in zip(items, loads):
        if needs_detail is not None and not needs_detail(load):
            continue
        known = PRICES.get(_price_key(load.load_id))
        if known is not None:
            quotes[load.load_id] = known
        elif len(missing) < limit:
            missing.append(row)

    for start in range(0, len(missing), PRICE_BATCH):
        batch = missing[start:start + PRICE_BATCH]
        try:
            answer = price({"loads": [_price_row(row, carrier_id) for row in batch],
                            "searchFileKey": file_key}) or {}
        except Exception as exc:  # noqa: BLE001 — без цены груз всё равно нужен
            LOG.warning("Echo: цены не получены (%s) — пришлю грузы без них", exc)
            break
        for quote in answer.get("data") or []:
            if isinstance(quote, Mapping) and quote.get("loadId") is not None:
                key = str(quote["loadId"])
                PRICES.put(_price_key(key), dict(quote))
                quotes[key] = quote
    return quotes


def _price_key(load_id: str) -> str:
    return f"echo-price:{load_id}"


def _price_row(item: Mapping[str, Any], carrier_id: str) -> dict:
    """Груз в том виде, в каком страница спрашивает его цену."""
    stops = [stop for stop in item.get("loadStops") or [] if isinstance(stop, Mapping)]
    kinds = {str(kind.get("truckType") or "") for kind in item.get("equipment") or []
             if isinstance(kind, Mapping)}
    services = item.get("specialServices") or []
    return {
        "carrierId": int(carrier_id) if str(carrier_id).isdigit() else carrier_id,
        "loadId": str(item.get("loadId") or ""),
        "pickupDate": ((stops[0].get("appointmentTime") or {}).get("endTime")
                       if stops else None),
        "totalMileage": item.get("loadedMiles"),
        "equipmentType": next(iter(kinds))[:1] if len(kinds) == 1 and all(kinds) else "V",
        "hazmat": any(str(service.get("name") or "").lower() == "hazmat"
                      for service in services if isinstance(service, Mapping)),
        "stops": [{**stop, "stopIndex": stop.get("stopOrder"),
                   "lat": (stop.get("location") or {}).get("lat"),
                   "long": (stop.get("location") or {}).get("lon")} for stop in stops],
        "isBookable": item.get("isBookable"),
        "customerKey": item.get("customerKey"),
    }


def _rate(quote: Mapping[str, Any] | None) -> str:
    """Цена Book Now — как её показывает сайт: меньшая из price и topSpend."""
    if not quote or not quote.get("isBookable", True):
        return ""
    price, top = _amount(quote.get("price")), _amount(quote.get("topSpend"))
    if not price:
        return ""
    return _money(round(min(price, top) if top else price))


def _booking(rate: str, quote: Mapping[str, Any] | None) -> str:
    """Book Now — с ценой; без неё — торг. Цену не узнали — ничего не утверждаем."""
    if rate:
        return "Book Now"
    return "Bid — ставку предлагаете сами" if quote is not None else ""


def _amount(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _place(stop: Mapping[str, Any]) -> str:
    """«Lewisville, TX (19 mi)» — подсыл в скобках, как у остальных бирж."""
    city, state = _title(stop.get("city")), str(stop.get("state") or "").strip()
    text = ", ".join(part for part in (city, state) if part)
    deadhead = stop.get("deadHead")
    if not text or deadhead in (None, ""):
        return text
    return f"{text} ({_number(deadhead)} mi)"


def _when(stop: Mapping[str, Any]) -> str:
    """«Fri Oct 23, 13:00–17:00 CT» — время склада, как его пишет сайт."""
    window_of = stop.get("appointmentTime") or {}
    text = window(_moment(window_of.get("startTime")), _moment(window_of.get("endTime")))
    if not text:
        return ""
    zone = str((stop.get("stopTimezoneInfo") or {}).get("abbreviation") or "").strip()
    return f"{text} {zone}" if zone else text


def _moment(value: Any) -> datetime | None:
    try:
        return datetime.strptime(str(value or "").strip(), STOP_TIME)
    except ValueError:
        return None


def _equipment(value: Any) -> str:
    names: list[str] = []
    for kind in value or []:
        if not isinstance(kind, Mapping):
            continue
        name = str(kind.get("displayName") or kind.get("truckType") or "").strip()
        if name and name not in names:
            names.append(name)
    return ", ".join(names)
