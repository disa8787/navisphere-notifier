"""Emerge: чтение грузов через GraphQL сайта.

Фильтр поиска Emerge держит в памяти браузера, и любая открытая вкладка его
перезаписывает — поэтому вкладки для чтения ненадёжны. Тот же сайт отдаёт
выдачу запросом `SpotLoads`, куда фильтр передаётся целиком. Каждый лейн
хранит свой фильтр, и вкладки бирже больше не нужны.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Mapping, Sequence

from .arrive import _money, _number
from .loads import Load
from .places import Place
from .search_config import Lane

LOG = logging.getLogger(__name__)

GRAPHQL_URL = "https://orion-bff.emergemarket.io/graphql"
BOARD_URL = "https://app.emergemarket.io/cp/source/spot/open"
# Страница одного груза. Сайт строит её из номера без первых трёх знаков:
# «Q114340109» → …/open/4340109.
LOAD_URL = BOARD_URL + "/{number}"
DEFAULT_PAGE_SIZE = 50
MAX_PAGES = 20

LOADS_QUERY = """query SpotLoads($page: PaginationInput!, $filters: LoadsFiltersInput!,
                  $captchaToken: String, $includeBinTotal: Boolean) {
  spotLoads(page: $page, filters: $filters, captchaToken: $captchaToken,
            includeBinTotal: $includeBinTotal) {
    items {
      id reference origin destination originDeadhead destinationDeadhead
      equipmentTypeName loadModeName typeName stopsCount lengthOfHaul weight
      bookItNowRate lowestCapacityProviderTotalRate shipmentProvider
      standardizedPickupDate publishedDate supportResponseStatus
      originStandardizedAppointmentType originStandardizedLoadingType
      destinationStandardizedAppointmentType destinationStandardizedLoadingType
    }
    total
    cursor
  }
}"""


def fetch_emerge_loads(client, lanes: Sequence[Lane], *,
                       page_size: int = DEFAULT_PAGE_SIZE) -> list[Load]:
    """Грузы всех лейнов: у каждого свой фильтр."""
    collected: list[Load] = []
    for lane in lanes:
        if not lane.lane_filter:
            LOG.warning("Emerge: у лейна «%s» нет фильтра — пропускаю. Добавьте его "
                        "через меню городами", lane.name)
            continue
        items = _items_of(client, lane.lane_filter, page_size)
        LOG.debug("Лейн «%s»: получено %s груз(ов)", lane.name, len(items))
        collected.extend(load_from_item(item, lane) for item in items)
    return collected


def load_from_item(item: Mapping[str, Any], lane: Lane) -> Load:
    """Строка выдачи Emerge → наш груз."""
    reference = str(item.get("reference") or item.get("id") or "").strip()
    book_now = item.get("bookItNowRate")
    return Load(
        load_id=reference,
        origin=_place(item.get("origin"), item.get("originDeadhead")),
        destination=_place(item.get("destination"), item.get("destinationDeadhead")),
        pickup_date=_day(item.get("standardizedPickupDate")),
        equipment=str(item.get("equipmentTypeName") or ""),
        miles=_number(item.get("lengthOfHaul")),
        weight=_number(item.get("weight")),
        stops=_number(item.get("stopsCount")),
        rate=_rate(book_now, item.get("lowestCapacityProviderTotalRate")),
        booking="Book It Now" if book_now else "",
        shipper=str(item.get("shipmentProvider") or ""),
        load_type=str(item.get("loadModeName") or ""),
        requirements=_appointments(item),
        lane=lane.name,
        url=load_url(str(item.get("reference") or "").strip()),
        posted=str(item.get("publishedDate") or ""),
        raw=dict(item),
    )


def load_url(reference: str) -> str:
    """Ссылка на сам груз; номер непривычного вида — на доску."""
    number = reference[3:]
    return LOAD_URL.format(number=number) if number.isdigit() else BOARD_URL


def place_of(place: Place) -> dict:
    """Город в том виде, в каком его хранит фильтр Emerge."""
    return {
        "latitude": place.latitude,
        "longitude": place.longitude,
        "country": place.country or "US",
        "state": place.state,
        "cities": [place.city],
        "description": f"{place.title}, USA",
    }


def _items_of(client, lane_filter: Mapping[str, Any], page_size: int) -> list[dict]:
    """Все страницы выдачи по фильтру лейна."""
    filters = {"loadStatus": "Open", **dict(lane_filter)}
    rows: list[dict] = []
    cursor = ""
    for number in range(MAX_PAGES):
        answer = client.ask(LOADS_QUERY, {
            "page": {"limit": page_size, "currentPage": number,
                     "sorting": {"sortField": "originDeadhead", "sortDirection": 1},
                     "cursor": cursor},
            "filters": filters,
            "captchaToken": "",
        }, name="SpotLoads") or {}
        block = answer.get("spotLoads") or {}
        page = block.get("items") or []
        rows.extend(page)
        cursor = str(block.get("cursor") or "")
        total = block.get("total")
        if not page or len(page) < page_size or (total is not None and len(rows) >= total):
            break
    return rows


def _place(name: Any, deadhead: Any) -> str:
    """«Evansville, IN (237 mi)» — как у остальных бирж, вместе с подсылом."""
    text = " ".join(str(name or "").split())
    if deadhead in (None, ""):
        return text
    return f"{text} ({_number(deadhead)} mi)"


def _day(value: Any) -> str:
    """«2026-10-14T00:00:00» → «Wed Oct 14»: время у Emerge в этом поле не указано."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return f"{moment.strftime('%a %b')} {moment.day}"


def _rate(book_now: Any, lowest: Any) -> str:
    """Ставка Book It Now, а если её нет — лучшая предложенная перевозчиками."""
    if book_now:
        return _money(round(float(book_now)))
    if lowest:
        return f"лучшая ставка {_money(round(float(lowest)))}"
    return ""


# Коды Emerge про погрузку и запись — по-человечески.
APPOINTMENTS = {
    "AppointmentScheduled": "по записи (назначена)",
    "AppointmentRequired": "нужна запись",
    "FCFS": "живая очередь (FCFS)",
    "Live": "живая погрузка",
    "Drop": "дроп",
}


def _human(value: Any) -> str:
    text = str(value or "").strip()
    return APPOINTMENTS.get(text, text)


def _appointments(item: Mapping[str, Any]) -> str:
    """Как грузят и разгружают: «забор FCFS, Live · доставка по записи»."""
    parts = []
    pickup = ", ".join(_human(value) for value in (item.get("originStandardizedAppointmentType"),
                                                    item.get("originStandardizedLoadingType"))
                       if value)
    drop = ", ".join(_human(value) for value in (item.get("destinationStandardizedAppointmentType"),
                                                  item.get("destinationStandardizedLoadingType"))
                     if value)
    if pickup:
        parts.append(f"забор {pickup}")
    if drop:
        parts.append(f"доставка {drop}")
    return " · ".join(parts)
