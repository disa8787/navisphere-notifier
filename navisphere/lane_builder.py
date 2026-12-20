"""Одно направление — сразу на всех биржах.

Человек называет два города, а каждая биржа ждёт своего: кто адрес с
координатами в параметрах, кто внутренние ключи в запросе. За образец берётся
уже работающий поиск этой биржи: в нём остаются все прочие фильтры — вес, тип
трейлера, радиусы, — меняются только города.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import ConfigError
from .places import Place
from .state_areas import ENDS, StateArea, spot_of

LOG = logging.getLogger(__name__)

# Что подставлять вместо значения параметра.
VALUES = {
    "city": lambda place: place.city,
    "state": lambda place: place.state,
    "lat": lambda place: _short(place.latitude),
    "lng": lambda place: _short(place.longitude),
    "title": lambda place: place.title,
    "location": lambda place: place.uber_location,
    "coord": lambda place: place.uber_coord,
    "zone": lambda place: place.zone,
    "key": lambda place: place.key,
}
# «drop» означает: параметр относится к прежнему городу, его надо убрать.
DROP = "drop"


def place_keys_of(source: Mapping[str, Any]) -> dict:
    """Карта «параметр адреса → что в него класть»."""
    keys = source.get("place_keys") or {}
    return dict(keys) if isinstance(keys, Mapping) else {}


def needs_arrive_keys(source: Mapping[str, Any]) -> bool:
    """Бирже нужны внутренние ключи городов Arrive (их даёт только сам Arrive)."""
    if source.get("city_setup") or not source.get("lane_filter"):
        return False
    return str((source.get("graphql") or {}).get("kind") or "arrive").lower() == "arrive"


def build_lane(source: Mapping[str, Any], origin: Place | StateArea,
               destination: Place | StateArea) -> dict:
    """Собирает направление для одной биржи.

    Конец может быть городом (`Place`) или несколькими штатами (`StateArea`): тогда в
    лейне остаётся пометка `states` — по ней бот отсеет грузы из других штатов.
    """
    name = f"{origin.title} → {destination.title}"
    areas = {end: place.states for end, place in zip(ENDS, (origin, destination))
             if isinstance(place, StateArea)}
    lane = _lane_for(source, name, origin, destination, by_states=bool(areas))
    if areas:
        lane["states"] = {end: list(codes) for end, codes in areas.items()}
    return lane


def _lane_for(source: Mapping[str, Any], name: str, origin, destination, *,
              by_states: bool) -> dict:
    if source.get("city_setup"):
        if by_states:
            raise ConfigError(f"«{_title(source)}» не умеет искать по штатам")
        return {"name": name,
                "setup": _steps_for(source["city_setup"], origin, destination),
                "expect": {"origin": origin.city, "destination": destination.city}}
    if source.get("lane_filter"):
        return {"name": name, "filter": _filter_for(source, origin, destination,
                                                    by_states=by_states)}

    keys = place_keys_of(source)
    sample = _sample_url(source)
    if not keys or not sample:
        raise ConfigError(
            f"«{_title(source)}» не умеет искать по городам: "
            "нет образца поиска или карты параметров"
        )
    return {"name": name, "url": _url_for(sample, keys, origin, destination)}


def _title(source: Mapping[str, Any]) -> str:
    return str(source.get("name") or source.get("slug") or "")


def _steps_for(template, origin: Place, destination: Place) -> list[dict]:
    """Шаги настройки с подставленными городами.

    Биржи с подсказками не принимают город целиком подставленным в поле: его
    печатают и выбирают из выпавшего списка. Шаблон при этом не меняется.
    """
    places = {"origin": origin.title, "destination": destination.title}
    steps = []
    for step in template:
        filled = {}
        for key, value in dict(step).items():
            filled[key] = value.format(**places) if isinstance(value, str) else value
        steps.append(filled)
    return steps


def _sample_url(source: Mapping[str, Any]) -> str:
    """Любой уже работающий поиск этой биржи — из него берём прочие фильтры."""
    template = str(source.get("lane_template") or "").strip()
    if template:
        return template
    for lane in source.get("lanes") or []:
        url = str(lane.get("url") or "").strip()
        if url:
            return url
    return ""


def _url_for(sample: str, keys: Mapping[str, Any], origin: Place, destination: Place) -> str:
    parts = urlsplit(sample)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))

    for side, place in (("origin", origin), ("destination", destination)):
        for parameter, what in (keys.get(side) or {}).items():
            if what == DROP:
                params.pop(parameter, None)
                continue
            make = VALUES.get(str(what))
            if make is None:
                LOG.warning("Не знаю, что класть в «%s» (%s)", parameter, what)
                continue
            params[parameter] = make(place)

    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(params, doseq=False), parts.fragment))


def _filter_for(source: Mapping[str, Any], origin, destination, *,
                by_states: bool = False) -> dict:
    """Фильтр для биржи, которая ищет запросом, а не адресом."""
    result = dict(source.get("lane_filter") or {})
    kind = str((source.get("graphql") or {}).get("kind") or "").lower()
    if kind == "emerge":
        result["origins"] = _emerge_spots(origin)
        result["destinations"] = _emerge_spots(destination)
        return result
    if kind == "echo":
        result["origin"] = _echo_spot(origin)
        result["destination"] = _echo_spot(destination)
        return result
    if by_states:
        raise ConfigError(f"«{_title(source)}» не умеет искать по штатам")
    result["PickupLocation"] = _point_of(origin)
    result["DropoffLocation"] = _point_of(destination)
    return result


def _emerge_spots(place) -> list[dict]:
    """Emerge ищет и по целому штату: точка штата и пустой список городов (проверено 08.12)."""
    if isinstance(place, StateArea):
        return [spot_of(code) for code in place.states]
    from .emerge import place_of  # noqa: PLC0415 — emerge тянет arrive, не наоборот

    return [place_of(place)]


def _echo_spot(place) -> dict:
    if isinstance(place, StateArea):
        return {"states": list(place.states)}
    from .echo import place_of  # noqa: PLC0415 — та же причина

    return place_of(place)


def _point_of(place: Place) -> dict:
    return {"Geolocation": f"POINT ({_short(place.longitude)} {_short(place.latitude)})",
            "LocationKey": place.key, "Zone": place.zone}


def _short(value: float) -> str:
    return f"{round(float(value), 5):g}"
