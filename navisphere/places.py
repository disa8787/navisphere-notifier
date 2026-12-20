"""Город по названию — в том виде, в каком его ждут биржи.

Человек пишет «Joliet, IL», а биржам нужны координаты, внутренние ключи и
по-разному записанные названия. Координаты одинаково годятся всем — их даёт
открытый справочник OpenStreetMap, без входа на какую-либо биржу. Свои ключи
городов нужны только Arrive, и их даёт лишь его собственный справочник.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from dataclasses import dataclass, replace

import requests

from .errors import ConfigError

LOG = logging.getLogger(__name__)

SUGGEST_QUERY = """query getLocationSuggestions($searchInput: String!) {
  getLocationSuggestions(searchInput: $searchInput) {
    data { CityName CityState CountryId Geolocation Id Name Value Zone }
  }
}"""

POINT = re.compile(r"POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)", re.I)

# OpenStreetMap просит представляться и спрашивать не чаще раза в секунду.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = "NavisphereBot/1.0 (freight load notifier)"
NOMINATIM_GAP_SECONDS = 1.1
TOWN_FIELDS = ("city", "town", "village", "hamlet", "municipality", "borough", "suburb")
# Карта маршрутов: «zoom 10» у обратного поиска — уровень города, а не улицы.
TOWN_ZOOM = 10
# Что считается городом у точки. Тауншип (municipality) и хутор (hamlet) биржи не знают;
# «suburb» без города бывает настоящим городом (Hialeah, FL).
REAL_TOWN_FIELDS = ("city", "town", "village", "borough", "suburb")
# Какие найденные места — сами населённые пункты (тогда имя берётся у них).
SETTLEMENT_TYPES = ("city", "town", "village", "hamlet", "borough", "suburb")
# Между городами — ближайший город в квадрате вокруг точки (полуширина в градусах
# широты: ~80 км, потом ~180 км).
NEAR_TOWN_SPANS = (0.75, 1.6)
NEAR_TOWN_LIMIT = 40
MAX_SUGGESTIONS = 6
MAX_QUERY_LENGTH = 80
NO_TOWN_HERE = "Тут нет города, который знают биржи, — нажмите ближе к городу или найдите его по имени"
_LAST_ASKED = [0.0]
_ASK_LOCK = threading.Lock()


@dataclass(frozen=True)
class Place:
    """Город со всем, что нужно биржам."""

    city: str
    state: str
    latitude: float
    longitude: float
    key: str = ""
    zone: str = ""
    country: str = "US"

    @property
    def title(self) -> str:
        """«Joliet, IL» — так город показывают человеку."""
        return f"{self.city}, {self.state}" if self.state else self.city

    @property
    def uber_location(self) -> str:
        """Uber пишет место целиком, вместе со страной."""
        return f"{self.title}, United States"

    @property
    def uber_coord(self) -> str:
        """Uber ждёт координаты одной строкой: «широта,долгота»."""
        return f"{_short(self.latitude)},{_short(self.longitude)}"


def parse_point(text) -> tuple[float, float] | None:
    """«POINT (-88.18 41.51)» → (широта, долгота)."""
    match = POINT.search(str(text or ""))
    if not match:
        return None
    longitude, latitude = float(match.group(1)), float(match.group(2))
    return latitude, longitude


def find_place(client, name: str) -> Place:
    """Ищет город по названию. «Joliet, IL» — с уточнением штата."""
    city, state = split_name(name)
    if not city:
        raise ConfigError("не указан город")

    answer = client.ask(SUGGEST_QUERY, {"searchInput": city}, name="getLocationSuggestions")
    items = ((answer or {}).get("getLocationSuggestions") or {}).get("data") or []
    places = [place for place in (_to_place(item) for item in items) if place is not None]

    if state:
        wanted = [place for place in places if place.state == state]
        if not wanted:
            known = ", ".join(sorted({place.state for place in places})) or "ничего"
            raise ConfigError(f"«{city}» в штате {state} не нашёл. Есть: {known}")
        return wanted[0]

    if not places:
        raise ConfigError(f"город «{city}» не нашёл")
    return places[0]


def find_place_open(name: str, *, get=None) -> Place:
    """Ищет город в OpenStreetMap: нужны только координаты, вход не нужен."""
    city, state = split_name(name)
    if not city:
        raise ConfigError("не указан город")
    params = {"city": city, "countrycodes": "us", "format": "jsonv2",
              "addressdetails": 1, "limit": 5}
    if state:
        params["state"] = state
    try:
        items = (get or _nominatim)(params) or []
    except (requests.RequestException, ValueError) as exc:
        raise ConfigError(f"справочник городов не отвечает ({exc}) — попробуйте позже") from exc

    places = [place for place in (_osm_place(item) for item in items) if place is not None]
    if state:
        places = [place for place in places if place.state == state]
    if not places:
        where = f" в штате {state}" if state else ""
        raise ConfigError(f"город «{city}»{where} не нашёл")
    return places[0]


def search_places(text: str, *, get=None) -> list[Place]:
    """Подсказки для поля поиска на карте: города США по началу названия."""
    query = " ".join(str(text or "").split())[:MAX_QUERY_LENGTH]
    if len(query) < 2:
        return []
    params = {"q": query, "countrycodes": "us", "format": "jsonv2", "addressdetails": 1,
              "limit": 2 * MAX_SUGGESTIONS, "featureType": "settlement"}
    items = _ask_open(get, params)
    found: dict[str, Place] = {}
    for item in items if isinstance(items, list) else []:
        place = _found_place(item) if isinstance(item, dict) else None
        if place is not None and place.city:
            found.setdefault(place.title.lower(), place)
    return list(found.values())[:MAX_SUGGESTIONS]


def place_near(latitude, longitude, *, get=None) -> Place:
    """Город у точки на карте: в него и ставится конец маршрута (координаты — его центр).

    Точка внутри города — этот город. Между городами справочник отвечает округом или
    тауншипом, которых биржи не знают, — тогда берётся ближайший город вокруг.
    """
    point = _checked_point(latitude, longitude)
    if point is None:
        raise ConfigError("точка на карте — это широта и долгота")
    place = _town_at(point, get)
    if place is not None:
        return place
    nearby = _towns_around(point, get)
    if nearby:
        return nearby[0]
    raise ConfigError(NO_TOWN_HERE)


def _town_at(point: tuple[float, float], get) -> Place | None:
    params = {"lat": point[0], "lon": point[1], "zoom": TOWN_ZOOM, "format": "jsonv2",
              "addressdetails": 1}
    item = _ask_open(get, params, url=NOMINATIM_REVERSE_URL)
    return _town_place(item) if isinstance(item, dict) and not item.get("error") else None


def _towns_around(point: tuple[float, float], get=None) -> list[Place]:
    """Города в квадрате вокруг точки, ближайшие первыми; ничего — квадрат побольше.

    «town» в запросе Nominatim понимает как «населённый пункт этого вида», а квадрат
    (`viewbox` + `bounded`) не даёт ему уйти за пределы карты вокруг точки.
    """
    latitude, longitude = point
    widen = 1 / max(math.cos(math.radians(latitude)), 0.2)
    for span in NEAR_TOWN_SPANS:
        box = (longitude - span * widen, latitude + span, longitude + span * widen,
               latitude - span)
        params = {"q": "town", "viewbox": ",".join(f"{edge:.4f}" for edge in box),
                  "bounded": 1, "countrycodes": "us", "format": "jsonv2",
                  "addressdetails": 1, "limit": NEAR_TOWN_LIMIT}
        items = _ask_open(get, params)
        found = [place for place in (_found_place(item) for item in items or []
                                     if isinstance(item, dict)) if place is not None]
        if found:
            return sorted(found, key=lambda place: _squared_distance(
                point, (place.latitude, place.longitude)))
    return []


def _squared_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Для сравнения «что ближе» хватает плоской оценки с поправкой на широту."""
    shrink = math.cos(math.radians((a[0] + b[0]) / 2))
    return (a[0] - b[0]) ** 2 + ((a[1] - b[1]) * shrink) ** 2


def _checked_point(latitude, longitude) -> tuple[float, float] | None:
    try:
        point = (float(latitude), float(longitude))
    except (TypeError, ValueError):
        return None
    if not (-90 <= point[0] <= 90 and -180 <= point[1] <= 180):
        return None
    return point


def _ask_open(get, params: dict, *, url: str = NOMINATIM_URL):
    try:
        return get(params) if get else _nominatim(params, url=url)
    except (requests.RequestException, ValueError) as exc:
        raise ConfigError(f"справочник городов не отвечает ({exc}) — попробуйте позже") from exc


def _found_place(item) -> Place | None:
    """Найденный по имени город — под его собственным именем.

    Посёлок внутри тауншипа (Atlanta, MI в Briley Township) справочник отдаёт с адресом
    тауншипа: имя берём у самого найденного места. Сам тауншип или округ — не город.
    """
    name = str(item.get("name") or "").strip()
    if str(item.get("addresstype") or "") in SETTLEMENT_TYPES and name:
        place = _osm_place(item)
        return replace(place, city=name) if place is not None else None
    return _town_place(item)


def _town_place(item) -> Place | None:
    """Только настоящий город: не округ, не тауншип и не хутор."""
    address = item.get("address") or {}
    if not any(address.get(field) for field in REAL_TOWN_FIELDS):
        return None
    return _osm_place(item, REAL_TOWN_FIELDS)


def _nominatim(params: dict, url: str = NOMINATIM_URL):
    with _ASK_LOCK:
        wait = NOMINATIM_GAP_SECONDS - (time.monotonic() - _LAST_ASKED[0])
        if wait > 0:
            time.sleep(wait)
        try:
            response = requests.get(url, params=params, timeout=20,
                                    headers={"User-Agent": USER_AGENT})
        finally:
            _LAST_ASKED[0] = time.monotonic()
    response.raise_for_status()
    return response.json()


def _osm_place(item, fields: tuple[str, ...] = TOWN_FIELDS) -> Place | None:
    address = item.get("address") or {}
    code = str(address.get("ISO3166-2-lvl4") or "")
    if not code.startswith("US-"):
        return None
    city = next((str(address[field]) for field in fields if address.get(field)),
                str(item.get("name") or ""))
    try:
        latitude, longitude = float(item["lat"]), float(item["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    return Place(city=city.strip(), state=code[3:].upper(), latitude=latitude,
                 longitude=longitude)


# Штаты США полным названием: «Jackson, Mississippi» — это MS, а не «MI» (Мичиган),
# как выходило, когда брали первые две буквы.
STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "florida": "FL",
    "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN",
    "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME",
    "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH",
    "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI",
    "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC", "washington dc": "DC", "washington, dc": "DC",
}


def split_name(name: str) -> tuple[str, str]:
    """«Joliet, IL» → («Joliet», «IL»). Штат можно и не писать; можно полным названием.

    Непонятный штат — ошибка с объяснением, а не город в чужом штате.
    """
    text = " ".join(str(name or "").split())
    if "," in text:
        city, _, state = text.partition(",")
        return city.strip().title(), _state_code(state)
    parts = text.rsplit(" ", 1)
    if len(parts) == 2 and len(parts[1]) == 2 and parts[1].isalpha():
        return parts[0].strip().title(), parts[1].upper()
    for full, code in sorted(STATES.items(), key=lambda item: -len(item[0])):
        if text.lower().endswith(" " + full):
            return text[:-len(full)].strip().title(), code
    return text.strip().title(), ""


def _state_code(state: str) -> str:
    """«IL», «Ill.» нет — «IL», «Illinois» → «IL». Пусто — штат не указан."""
    clean_state = state.strip().strip(".").lower()
    if not clean_state:
        return ""
    if len(clean_state) == 2 and clean_state.isalpha():
        return clean_state.upper()
    if clean_state in STATES:
        return STATES[clean_state]
    raise ConfigError(f"не понял штат «{state.strip()}» — напишите двумя буквами, "
                      "например Joliet, IL")


def _to_place(item) -> Place | None:
    point = parse_point(item.get("Geolocation"))
    if point is None:
        return None
    latitude, longitude = point
    return Place(
        city=str(item.get("CityName") or "").strip(),
        state=str(item.get("CityState") or "").strip().upper(),
        latitude=latitude,
        longitude=longitude,
        key=str(item.get("Value") or ""),
        zone=str(item.get("Zone") or ""),
    )


def _short(value: float) -> str:
    """Координата без хвоста из нулей: биржам хватает пяти знаков."""
    return f"{round(float(value), 5):g}"
