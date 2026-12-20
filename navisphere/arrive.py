"""Arrive Logistics: чтение грузов через GraphQL сайта.

Разметку биржи читать оказалось ненадёжно: выдача листается по 50 строк, детали
груза раскрываются кликом и только на вкладке переднего плана, а лишние вкладки
подмешивают чужие направления. Тот же сайт отдаёт всё это одним запросом —
и список целиком, и карточку по номеру груза. Фильтры берём из сохранённых
поисков пользователя: он настраивает их в своём окне, бот только читает.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from .cards import CACHE as CARDS, fill_in
from .errors import FetchError, SessionExpired
from .loads import Load
from .search_config import Lane
from .timewindow import window

try:  # Python 3.9+ — но на всякий случай не роняем импорт модуля
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

LOG = logging.getLogger(__name__)

GRAPHQL_URL = "https://carrier.arrivelogistics.com/graphql"
LOAD_URL = "https://carrier.arrivelogistics.com/load/{load_id}"
DEFAULT_PAGE_SIZE = 100
# Страховка от бесконечного листания, если сервер соврёт про общее число.
MAX_PAGES = 20
# Карточка — отдельный запрос на груз. Новых за цикл бывает немного, но предел нужен.
DEFAULT_DETAIL_LIMIT = 40

USER_QUERY = "query getCurrentUser { getCurrentUser { UserId FullName } }"

SEARCHES_QUERY = """query getSavedSearchesByUserId($userId: Int!) {
  getSavedSearchesByUserId(userId: $userId) { UserSearchId Name SearchParametersJson }
}"""

LOADS_QUERY = """query getLoads($loadFilter: LoadFilter!, $loadSort: SortBy!, $pagination: PaginationInput!) {
  getLoads(loadFilter: $loadFilter, loadSort: $loadSort, pagination: $pagination) {
    totalRecords
    data {
      LoadBoardId LoadStatus CreatedOn TopSpend IsBookItNow
      PickupEarlyCity PickupEarlyStateCode PickupApptEarliest PickupApptLatest
      PickupDeadheadInMiles PickupLocationIANACode
      DeliveryLateCity DeliveryLateStateCode DeliveryApptEarliest DeliveryApptLatest
      DeliveryDeadheadInMiles DeliveryLocationIANACode
      EquipmentType EquipmentSize Miles Weight NumberOfStops CargoValue
    }
  }
}"""

DETAIL_QUERY = """query getLoadById($loadNumber: Int!) {
  getLoadById(loadNumber: $loadNumber) {
    LoadBoardId LoadType Length EquipmentSize CargoValue Comments
    Commodities { Description PieceCount PieceTypeDescription Weight }
    SealRequired FoodGradeRequired TarpsRequired TwicNeeded DropTrailer IsTeam IsHazmat
  }
}"""

SORT = {"ColumnToSort": "PickupDeadheadInMiles", "SortDirection": "ASC"}

# Поля фильтра, которые сервер принимает как есть.
PLAIN_FILTER_FIELDS = (
    "PickupApptEarliest", "PickupApptLatest", "DeliveryApptEarliest", "DeliveryApptLatest",
    "LoadNumbers", "MaxStops", "EquipmentSizes", "Weight", "Miles", "EquipmentTypes",
    "PickupRadius", "DropoffRadius", "Speciality", "Price", "RPM", "LoadTypes",
)

# Флаги карточки, которые имеет смысл показать водителю.
REQUIREMENT_LABELS = {
    "SealRequired": "Seal Required",
    "FoodGradeRequired": "Food Grade",
    "TarpsRequired": "Tarps Required",
    "TwicNeeded": "TWIC",
    "DropTrailer": "Drop Trailer",
    "IsTeam": "Team",
    "IsHazmat": "Hazmat",
}


def fetch_arrive_loads(client, lanes: Sequence[Lane], *, needs_detail: Callable | None = None,
                       page_size: int = DEFAULT_PAGE_SIZE,
                       detail_limit: int = DEFAULT_DETAIL_LIMIT,
                       on_type: Callable | None = None) -> list[Load]:
    """Грузы всех лейнов: фильтр берётся из одноимённого сохранённого поиска.

    :param on_type: `(направление, тип трейлера, ошибка или None)` — как прочитался каждый
        тип, когда у направления их несколько (каждый ищется своим запросом).
    """
    collected: list[Load] = []
    details_left = detail_limit
    searches = None

    for lane in lanes:
        if lane.lane_filter:
            # Направление задано городами — фильтр уже готов.
            rows = _loads_by_type(client, lane, page_size, on_type)
        else:
            if searches is None:
                searches = _saved_searches(client)
            wanted = lane.saved_search or lane.name
            params = searches.get(wanted.strip().lower())
            if params is None:
                raise FetchError(
                    f"в Arrive нет сохранённого поиска «{wanted}». "
                    f"Есть: {', '.join(sorted(searches)) or '—'}"
                )
            rows = _loads_of_search(client, params, page_size)
        LOG.debug("Лейн «%s»: получено %s груз(ов)", lane.name, len(rows))
        loads = [load_from_record(row, lane) for row in rows]
        wanted = [index for index, load in enumerate(loads)
                  if needs_detail is not None and needs_detail(load)][:max(details_left, 0)]
        details_left -= len(wanted)
        collected.extend(fill_in(loads, wanted, lambda load: _read_detail(client, load)))
    return collected


def load_filter_from_search(params: Mapping[str, Any]) -> dict:
    """Превращает сохранённый поиск в фильтр, понятный серверу.

    В сохранённом виде лежит состояние интерфейса: города — списком объектов с
    иконками и классами. Серверу нужен один город и только три его поля.
    """
    pickup = _place(params.get("PickupLocation"))
    dropoff = _place(params.get("DropoffLocation"))
    if not pickup and not dropoff:
        raise FetchError("сохранённый поиск без города отправления и назначения")

    result: dict[str, Any] = {name: params.get(name) for name in PLAIN_FILTER_FIELDS}
    result["PickupLocation"] = pickup
    result["DropoffLocation"] = dropoff
    return result


def load_from_record(row: Mapping[str, Any], lane: Lane) -> Load:
    """Строка выдачи → наш груз."""
    load_id = str(row.get("LoadBoardId") or "").strip()
    return Load(
        load_id=load_id,
        origin=_place_text(row.get("PickupEarlyCity"), row.get("PickupEarlyStateCode"),
                           row.get("PickupDeadheadInMiles")),
        destination=_place_text(row.get("DeliveryLateCity"), row.get("DeliveryLateStateCode"),
                                row.get("DeliveryDeadheadInMiles")),
        pickup_date=_window(row.get("PickupApptEarliest"), row.get("PickupApptLatest"),
                            row.get("PickupLocationIANACode")),
        delivery_date=_window(row.get("DeliveryApptEarliest"), row.get("DeliveryApptLatest"),
                              row.get("DeliveryLocationIANACode")),
        equipment=str(row.get("EquipmentType") or ""),
        miles=_number(row.get("Miles")),
        rate=_rate(row.get("TopSpend")),
        stops=_number(row.get("NumberOfStops")),
        weight=_number(row.get("Weight")),
        booking="Book It Now" if row.get("IsBookItNow") else "",
        cargo_value=_money(row.get("CargoValue")),
        eq_length=_length(row.get("EquipmentSize")),
        lane=lane.name,
        url=LOAD_URL.format(load_id=load_id) if load_id else "",
        posted=str(row.get("CreatedOn") or ""),
        raw=dict(row),
    )


def with_details(load: Load, detail: Mapping[str, Any]) -> Load:
    """Дополняет груз данными карточки: что везём, сколько мест, требования."""
    if not detail:
        return load

    commodities = [item for item in (detail.get("Commodities") or []) if item]
    first = commodities[0] if commodities else {}
    known: dict[str, str] = {
        "commodity": ", ".join(_title(item.get("Description")) for item in commodities
                               if item.get("Description")),
        "pallets": _pieces(first),
        "load_type": str(detail.get("LoadType") or ""),
        "eq_length": _length(detail.get("EquipmentSize") or detail.get("Length")),
        "cargo_value": _money(detail.get("CargoValue")),
        "requirements": _requirements(detail),
    }
    filled = {name: value for name, value in known.items() if value}
    return replace(load, **filled) if filled else load


def _saved_searches(client) -> dict[str, dict]:
    """Сохранённые поиски пользователя: имя (как он его назвал) → параметры."""
    import json

    user = (client.ask(USER_QUERY, name="getCurrentUser") or {}).get("getCurrentUser") or {}
    user_id = user.get("UserId")
    if not user_id:
        raise FetchError("Arrive не сказал, кто вошёл — проверьте, что вы залогинены")

    answer = client.ask(SEARCHES_QUERY, {"userId": int(user_id)},
                        name="getSavedSearchesByUserId") or {}
    found = {}
    for item in answer.get("getSavedSearchesByUserId") or []:
        name = str(item.get("Name") or "").strip()
        try:
            found[name.lower()] = json.loads(item.get("SearchParametersJson") or "{}")
        except (TypeError, ValueError):
            LOG.warning("Сохранённый поиск «%s» не разобрался", name)
    return found


def _loads_by_type(client, lane: Lane, page_size: int, on_type: Callable | None) -> list[dict]:
    """Выдача направления. Несколько типов трейлера — каждый своим запросом.

    25.11 запрос с `EquipmentTypes: ["V", "R"]` Arrive не принял («Cannot return null …
    getLoads») — и направление шесть часов не искалось целиком, фургоны тоже. Теперь
    отказ одного типа не прячет остальные, а называется по имени (`on_type`).
    """
    lane_filter = dict(lane.lane_filter)
    kinds = [str(kind) for kind in lane_filter.get("EquipmentTypes") or []]
    if len(kinds) <= 1:
        return _loads_of_filter(client, lane_filter, page_size)
    rows: list[dict] = []
    seen: set[str] = set()
    failures: list[FetchError] = []
    for kind in kinds:
        label = TRAILER_NAMES.get(kind, kind)
        try:
            part = _loads_of_filter(client, {**lane_filter, "EquipmentTypes": [kind]}, page_size)
        except SessionExpired:
            raise
        except FetchError as exc:
            failures.append(exc)
            _report(on_type, lane.name, label, str(exc).splitlines()[0][:200])
            continue
        _report(on_type, lane.name, label, None)
        for item in part:
            number = str(item.get("LoadBoardId") or "")
            if number and number in seen:
                continue
            seen.add(number)
            rows.append(item)
    if failures and len(failures) == len(kinds):
        raise failures[0]
    return rows


# Коды трейлеров Arrive → как их зовёт человек (equipment.py).
TRAILER_NAMES = {"V": "Dry Van", "R": "Reefer", "F": "Flatbed", "PO": "Power Only"}


def _report(on_type: Callable | None, lane: str, kind: str, error: str | None) -> None:
    if on_type is None:
        return
    try:
        on_type(lane, kind, error)
    except Exception as exc:  # noqa: BLE001 — отчёт не должен ронять чтение
        LOG.debug("Отчёт о типе трейлера не принят: %s", exc)


def _loads_of_search(client, params: Mapping[str, Any], page_size: int) -> list[dict]:
    """Все страницы выдачи одного сохранённого поиска."""
    return _loads_of_filter(client, load_filter_from_search(params), page_size)


def _loads_of_filter(client, load_filter: Mapping[str, Any], page_size: int) -> list[dict]:
    """Все страницы выдачи по готовому фильтру."""
    rows: list[dict] = []
    total = None

    for number in range(1, MAX_PAGES + 1):
        answer = _ask_loads(client, {
            "loadFilter": load_filter,
            "loadSort": SORT,
            "pagination": {"pageNumber": number, "pageSize": page_size},
        })
        block = answer.get("getLoads") or {}
        page = block.get("data") or []
        rows.extend(page)
        total = block.get("totalRecords") if total is None else total
        if not page or (total is not None and len(rows) >= total):
            break
    return rows


# Сервер Arrive иногда отвечает на getLoads пустотой, где её быть не может, — разовый
# сбой на их стороне: повтор через секунду обычно проходит.
FLAKY_LOADS = "Cannot return null for non-nullable field"
RETRY_PAUSE_SECONDS = 1.0


def _ask_loads(client, variables: Mapping[str, Any]) -> dict:
    try:
        return client.ask(LOADS_QUERY, variables, name="getLoads") or {}
    except FetchError as exc:
        if FLAKY_LOADS not in str(exc):
            raise
        LOG.info("Arrive: сервер ответил «%s» — повторяю запрос", FLAKY_LOADS)
        time.sleep(RETRY_PAUSE_SECONDS)
        return client.ask(LOADS_QUERY, variables, name="getLoads") or {}


def _read_detail(client, load: Load) -> Load:
    """Карточка груза. Её отсутствие — не повод терять сам груз.

    Удачный ответ запоминается: иначе карточки отсеянных правилами грузов
    запрашивались бы каждый цикл заново.
    """
    key = f"arrive:{load.load_id}"
    card = CARDS.get(key)
    if card is None:
        try:
            answer = client.ask(DETAIL_QUERY, {"loadNumber": int(load.load_id)},
                                name="getLoadById") or {}
        except (FetchError, ValueError) as exc:
            LOG.debug("Карточка груза %s не прочиталась: %s", load.load_id, exc)
            return load
        card = answer.get("getLoadById") or {}
        if card:
            CARDS.put(key, card)
    return with_details(load, card)


def _place(items: Any) -> dict | None:
    """Город из сохранённого поиска в том виде, в каком его ждёт сервер."""
    if isinstance(items, Mapping):
        items = [items]
    if not isinstance(items, Iterable) or isinstance(items, (str, bytes)):
        return None
    for item in items:
        if not isinstance(item, Mapping):
            continue
        return {"Geolocation": item.get("Geolocation"),
                "LocationKey": item.get("Value") or item.get("LocationKey"),
                "Zone": item.get("Zone")}
    return None


def _place_text(city: Any, state: Any, deadhead: Any) -> str:
    """«Lincolnshire, IL (7 mi)» — как на самом сайте, вместе с подплечом."""
    city = _title(city)
    state = str(state or "").strip().upper()
    where = ", ".join(part for part in (city, state) if part)
    if deadhead in (None, ""):
        return where
    return f"{where} ({_number(deadhead)} mi)".strip()


def _window(early: Any, late: Any, zone_name: Any) -> str:
    """Окно остановки в её часовом поясе: «Fri Oct 9, 08:00–15:00» или одно время."""
    begin = _local(early, zone_name)
    if begin is None:
        return str(early or "").strip()
    return window(begin, _local(late, zone_name))


def _local(value: Any, zone_name: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    zone = _zone(zone_name)
    return moment.astimezone(zone) if zone is not None else moment


def _zone(name: Any):
    text = str(name or "").strip()
    if not text or ZoneInfo is None:
        return None
    try:
        return ZoneInfo(text)
    except Exception:  # noqa: BLE001 — неизвестный пояс: покажем в UTC
        return None


def _number(value: Any) -> str:
    if value in (None, ""):
        return ""
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value).strip()


def _money(value: Any) -> str:
    number = _number(value)
    return f"${number}" if number else ""


def _rate(value: Any) -> str:
    """У Arrive ставка показана не всегда: иначе так и пишут «Contact Rep»."""
    money = _money(value)
    return money or "Contact Rep"


def _length(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text if text.endswith("'") else f"{text}'"


def _pieces(commodity: Mapping[str, Any]) -> str:
    """«60 Pallets» — сколько мест и в чём."""
    count = _number(commodity.get("PieceCount"))
    kind = _title(commodity.get("PieceTypeDescription"))
    return " ".join(part for part in (count, kind) if part)


def _requirements(detail: Mapping[str, Any]) -> str:
    """Только включённые требования — выключенные перечислять незачем."""
    names = [label for field, label in REQUIREMENT_LABELS.items() if detail.get(field)]
    return ", ".join(names)


def _title(value: Any) -> str:
    """Сайт пишет и «GROCERY ITEMS», и «fort worth» — приводим к читаемому виду."""
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    if text.isupper() or text.islower():
        return text.title()
    return text
