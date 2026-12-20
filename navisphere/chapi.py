"""C.H. Robinson: чтение грузов через поисковый запрос сайта.

Страница Find Loads сама берёт выдачу запросом `search/v1/shipments/search`, и
тело этого запроса — ровно те параметры, что лежат в ссылке лейна. Поэтому лейн
остаётся ссылкой (её удобно открыть в браузере), а читается запросом: быстрее,
без вкладок и без разметки, которая может поменяться.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qsl, quote, urlsplit

from .arrive import _money, _number, _title
from .loads import Load
from .search_config import Lane
from .timewindow import window

LOG = logging.getLogger(__name__)

SEARCH_URL = "https://api.navispherecarrier.com/search/v1/shipments/search"
# Поиск по номеру груза — так сайт сам открывает один груз: в выдаче только он.
LOAD_URL = "https://www.navispherecarrier.com/find-loads/single?loadNumber={number}"

# Что из ссылки лейна понимает поиск. Остальное — флаги самой страницы.
NUMBER_FIELDS = {
    "originLatitude", "originLongitude", "originRadiusMiles",
    "destinationLatitude", "destinationLongitude", "destinationRadiusMiles",
    "weightMin", "weightMax", "milesMin", "milesMax",
}
TEXT_FIELDS = {
    "originCity", "originStateProvinceCode", "originCountryCode", "originCountryName",
    "originExampleZipCode", "destinationCity", "destinationStateProvinceCode",
    "destinationCountryCode", "destinationCountryName", "destinationExampleZipCode", "mode",
}
# То, что страница всегда добавляет от себя.
DEFAULTS = {"hazmatLoad": False, "deSpirLoad": False, "weightMin": None, "milesMin": None,
            "milesMax": None, "preferredCurrencyCode": "USD"}

EQUIPMENT = {"V": "Van", "R": "Reefer", "F": "Flatbed", "VR": "Van or Reefer"}
REQUIREMENT_FLAGS = {
    "hasDropTrailer": "Drop Trailer",
    "isTeamFlag": "Team",
    "isHazMat": "Hazmat",
    "isTankerEndorsementRequired": "Tanker",
    "isPartial": "Partial",
    "isPowerOnly": "Power Only",
    "isCtpatCertificationRequired": "CTPAT",
}


def body_from_url(url: str) -> dict:
    """Тело поискового запроса из ссылки лейна."""
    body: dict[str, Any] = dict(DEFAULTS)
    for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=False):
        if key in NUMBER_FIELDS:
            body[key] = _to_number(value)
        elif key in TEXT_FIELDS:
            body[key] = value
    return body


def fetch_ch_loads(post: Callable[[dict], Any], lanes: Sequence[Lane]) -> list[Load]:
    """Грузы всех лейнов. `post` отправляет тело поиска и возвращает ответ."""
    collected: list[Load] = []
    for lane in lanes:
        if not lane.url:
            LOG.warning("C.H. Robinson: у лейна «%s» нет ссылки — пропускаю", lane.name)
            continue
        answer = post(body_from_url(lane.url)) or {}
        results = answer.get("results") or []
        LOG.debug("Лейн «%s»: получено %s груз(ов)", lane.name, len(results))
        collected.extend(load_from_result(result, lane) for result in results)
    return collected


def load_from_result(result: Mapping[str, Any], lane: Lane) -> Load:
    """Груз из ответа поиска → наш груз."""
    stops = result.get("stops") or []
    first_stop = (stops[0] or {}) if stops else {}
    web_only = bool(result.get("isWebExclusive"))
    rate = result.get("binRateCost")
    number = str(result.get("number") or "").strip()
    return Load(
        load_id=number,
        origin=_place(result.get("originCity"), result.get("originStateProvinceCode"),
                      result.get("deadheadDistance")),
        destination=_place(result.get("destinationCity"),
                           result.get("destinationStateProvinceCode"),
                           result.get("destinationDeadheadDistance")),
        pickup_date=_when_range(result.get("pickupDateRange"), result.get("readyDateTime")),
        delivery_date=_when_range(result.get("dropoffDateRange"),
                                  result.get("deliverByDateTime")),
        equipment=EQUIPMENT.get(str(result.get("equipmentCode") or ""),
                                str(result.get("equipmentCode") or "")),
        eq_length=_length(result.get("equipmentLength")),
        miles=_number(result.get("distance")),
        weight=_number(result.get("weight")),
        stops=_number(result.get("stopCount")),
        rate=_money(round(float(rate))) if rate else "",
        # Так же, как на сайте: только онлайн — «Online only», иначе бронь звонком.
        booking="" if web_only else "Contact CHR",
        tag="Online only" if web_only else "",
        shipper=str(((first_stop.get("warehouse") or {}).get("name")) or ""),
        requirements=", ".join(label for flag, label in REQUIREMENT_FLAGS.items()
                               if result.get(flag)),
        contact=str(result.get("bookingContactPhoneNumber") or ""),
        posted=str(result.get("activityDate") or ""),
        lane=lane.name,
        url=LOAD_URL.format(number=quote(number, safe="")) if number else lane.url,
        raw=dict(result),
    )


def _place(city: Any, state: Any, deadhead: Any) -> str:
    where = ", ".join(part for part in (_title(city), str(state or "").strip().upper()) if part)
    if deadhead in (None, ""):
        return where
    return f"{where} ({round(float(deadhead))} mi)"


def _when_range(span: Any, fallback: Any) -> str:
    """Окно остановки: «Fri Oct 16, 08:00–15:00» у открытого, одно время — у записи.

    CH отдаёт местное время остановки. Без окна — только день из `fallback`.
    """
    data = span if isinstance(span, Mapping) else {}
    begin = _moment(data.get("startDateTime"))
    if begin is None:
        moment = _moment(fallback)
        return window(moment) if moment is not None else str(fallback or "").strip()
    return window(begin, _moment(data.get("endDateTime")))


def _moment(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _length(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{int(number)}'" if number > 0 else ""


def _to_number(value: str):
    try:
        number = float(value)
    except ValueError:
        return value
    return int(number) if number.is_integer() and "." not in value else number
