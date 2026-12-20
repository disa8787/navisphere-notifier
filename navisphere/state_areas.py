"""Конец маршрута «по штатам»: вместо города с кругом — несколько целых штатов.

Круг вокруг города захватывает и соседние штаты, которые не нужны. Поэтому конец
маршрута можно задать списком штатов: «FL → IN, OH, IL, WI».

Биржи умеют это по-разному. Echo и Emerge ищут по штатам сами. CH и Uber ищут
только кругом — им даётся круг, накрывающий все выбранные штаты, а лишнее бот
отсеивает сам по штату в строке груза (`keep_in_states`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .errors import ConfigError
from .us_states_data import STATE_BOXES

ENDS = ("origin", "destination")
EARTH_MILES = 3958.8
# Запас круга сверх самой дальней точки штатов: города на границе, неточность рамок.
COVER_MARGIN_MILES = 25
# CH принял круг в 1000 миль (проверено 08.12); больше и не нужно — это полстраны.
MAX_COVER_MILES = 1000
MAX_STATES = 20
# «Dallas, TX (12 mi)» — штат груза в строке биржи.
STATE_IN_TEXT = re.compile(r",\s*([A-Za-z]{2})\b(?=[^,]*$)")
SEPARATORS = re.compile(r"\s*(?:[,;/+&]|\s(?:and|и)\s)\s*", re.I)
NAMES = {name.lower(): code for code, (name, *_rest) in STATE_BOXES.items()}
NAMES.update({"washington dc": "DC", "washington, dc": "DC", "district of columbia": "DC"})


@dataclass(frozen=True)
class StateArea:
    """Несколько штатов как один конец маршрута.

    Поля как у `places.Place`, чтобы биржи, ищущие кругом, брали его так же, как город:
    центр и радиус — круг, накрывающий все штаты; города нет.
    """

    states: tuple[str, ...]
    latitude: float
    longitude: float
    miles: int
    city: str = ""
    state: str = ""
    key: str = ""
    zone: str = ""
    country: str = "US"

    @property
    def title(self) -> str:
        """«IN, OH, IL, WI» — так конец показывают человеку и так зовут маршрут."""
        return ", ".join(self.states)

    @property
    def uber_location(self) -> str:
        """Один штат Uber ищет сам («TX, United States»), несколько — кругом."""
        return f"{self.title}, United States"

    @property
    def uber_coord(self) -> str:
        return f"{_short(self.latitude)},{_short(self.longitude)}"


def code_of(text: str) -> str:
    """«IN», «in», «Indiana» → «IN»; не штат — пустая строка."""
    word = " ".join(str(text or "").split()).strip(" .")
    if len(word) == 2 and word.upper() in STATE_BOXES:
        return word.upper()
    return NAMES.get(word.lower(), "")


def parse_states(text: str) -> tuple[str, ...] | None:
    """«IN, OH, IL, WI», «Indiana and Ohio», «FL» → коды штатов. Не штаты — None.

    «New York, NY» и «Indiana, PA» — это города (название и штат), а не два штата.
    """
    raw = " ".join(str(text or "").split())
    if not raw:
        return None
    tokens = [token for token in SEPARATORS.split(raw) if token]
    if len(tokens) == 1 and " " in tokens[0] and not code_of(tokens[0]):
        tokens = tokens[0].split()   # «IN OH IL» — коды через пробел
    codes = [code_of(token) for token in tokens]
    if not codes or not all(codes):
        return None
    if len(tokens) == 2 and len(tokens[0]) > 2 and len(tokens[1]) == 2 and "," in raw:
        return None   # «Название, ST» — город
    return _unique(codes)


def clean_states(value: Any) -> tuple[str, ...]:
    """Штаты, пришедшие с карты: список кодов. Пусто, чужое или слишком много — ConfigError."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise ConfigError("штаты — список, например [\"IN\", \"OH\"]")
    codes = [code_of(str(item)) for item in value]
    if not codes:
        raise ConfigError("не выбрано ни одного штата")
    if not all(codes):
        raise ConfigError("такого штата нет на карте")
    if len(set(codes)) > MAX_STATES:
        raise ConfigError(f"штатов — не больше {MAX_STATES} на конец маршрута")
    return _unique(codes)


def area_of(states: Iterable[str]) -> StateArea:
    """Штаты → конец маршрута с кругом, который их накрывает."""
    codes = clean_states(list(states))
    boxes = [STATE_BOXES[code] for code in codes]
    south = min(box[1] for box in boxes)
    west = min(box[2] for box in boxes)
    north = max(box[3] for box in boxes)
    east = max(box[4] for box in boxes)
    center = ((south + north) / 2, (west + east) / 2)
    farthest = max(_miles(center, corner) for box in boxes
                   for corner in ((box[1], box[2]), (box[1], box[4]),
                                  (box[3], box[2]), (box[3], box[4])))
    miles = min(MAX_COVER_MILES, int(math.ceil((farthest + COVER_MARGIN_MILES) / 10) * 10))
    return StateArea(states=codes, latitude=round(center[0], 4),
                     longitude=round(center[1], 4), miles=miles)


def spot_of(code: str) -> dict:
    """Целый штат в фильтре Emerge: точка штата и пустой список городов."""
    *_box, latitude, longitude = STATE_BOXES[code]
    return {"latitude": latitude, "longitude": longitude, "country": "US", "state": code,
            "cities": [], "description": f"{code}, USA"}


def lane_states(lane: Any) -> dict[str, tuple[str, ...]]:
    """Какие концы лейна заданы штатами: {"destination": ("IN", "OH")} — из словаря
    search.json или из `Lane`."""
    raw = lane.get("states") if isinstance(lane, Mapping) else getattr(lane, "states", None)
    if not isinstance(raw, Mapping):
        return {}
    found = {}
    for end in ENDS:
        codes = tuple(code for code in (code_of(str(item)) for item in raw.get(end) or [])
                      if code)
        if codes:
            found[end] = codes
    return found


def state_in(text: str) -> str:
    """Штат из строки груза: «Dallas, TX (12 mi)» → «TX»; не понять — пустая строка."""
    before = str(text or "").split("(", 1)[0]
    match = STATE_IN_TEXT.search(before.strip())
    return match.group(1).upper() if match else ""


def in_states(text: str, states: Iterable[str]) -> bool:
    """Груз в одном из этих штатов? Штат не прочитался — считаем, что да: молча терять
    грузы хуже, чем прислать лишний."""
    state = state_in(text)
    return not state or state in set(states)


def _unique(codes: Iterable[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for code in codes:
        if code not in seen:
            seen.append(code)
    return tuple(seen)


def _miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    hav = (math.sin((lat2 - lat1) / 2) ** 2
           + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2)
    return 2 * EARTH_MILES * math.asin(math.sqrt(hav))


def _short(value: float) -> str:
    return f"{round(float(value), 5):g}"
