"""Настройки бота из меню: правила, тихие часы, радиусы маршрутов.

Всё по-прежнему хранится в search.json — но править его руками больше не нужно.
Каждое значение проверяется, а перед каждой правкой делается снимок (`history`),
так что любое изменение можно вернуть из меню. Бот перечитывает search.json перед
каждым циклом — правки действуют со следующего опроса.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import history
from .editing import EDITS
from .errors import ConfigError
from .rules import QuietHours, Rules
from .state_areas import lane_states

MAX_WEIGHT_LIMIT = 80_000
MAX_RATE = 20.0
MIN_RADIUS, MAX_RADIUS = 10, 500
# Как радиус называется в поиске каждой биржи.
URL_RADIUS = {"originRadiusMiles": "origin", "destinationRadiusMiles": "destination",
              "pickupRadius": "origin", "dropoffRadius": "destination"}
FILTER_RADIUS = {"originDeadhead": "origin", "destinationDeadhead": "destination"}
# Arrive хранит радиус номером пункта своего списка: 0, 50, 100 … 500 миль.
ARRIVE_RADIUS_MILES = (0, 50, 100, 150, 200, 250, 300, 400, 500)
INDEX_RADIUS = {"PickupRadius": "origin", "DropoffRadius": "destination"}
RULE_NAMES = {"max_weight": "вес до", "min_rate_per_mile": "ставка от $/mi",
              "hot_rate_per_mile": "🔥 от $/mi"}


def read(search_path: Path) -> dict:
    """Всё, что показывает экран настроек."""
    data = _read(search_path)
    rules = Rules.parse(data.get("filters"))
    return {
        "rules": {"max_weight": rules.max_weight,
                  "min_rate_per_mile": rules.min_rate_per_mile,
                  "hot_rate_per_mile": rules.hot_rate_per_mile},
        "quiet": rules.quiet.as_dict(),
        "routes": _routes(data),
    }


def update_rules(search_path: Path, changes: Mapping[str, Any]) -> dict:
    """Вес, минимальная ставка, порог 🔥 — для всех бирж сразу."""
    with EDITS:
        data = _read(search_path)
        filters = dict(data.get("filters") or {})
        said = []
        for key, value in dict(changes).items():
            if key not in RULE_NAMES:
                continue
            filters[key] = _rule_value(key, value)
            said.append(f"{RULE_NAMES[key]} {_shown(filters[key])}")
        if not said:
            raise ConfigError("нечего менять")
        Rules.parse(filters)
        _save(search_path, {**data, "filters": filters}, "Правила: " + ", ".join(said))
    return read(search_path)["rules"]


def update_quiet(search_path: Path, quiet: Mapping[str, Any]) -> dict:
    """Тихие часы: когда и что присылать ночью."""
    with EDITS:
        data = _read(search_path)
        parsed = QuietHours.parse(quiet)
        filters = {**dict(data.get("filters") or {}), "quiet": parsed.as_dict()}
        reason = (f"Тихие часы: {parsed.start}–{parsed.end}, "
                  f"{'только 🔥' if parsed.mode == 'hot_only' else 'ничего'}"
                  if parsed.enabled else "Тихие часы выключены")
        _save(search_path, {**data, "filters": filters}, reason)
    return parsed.as_dict()


def set_radius(search_path: Path, route: str, *, origin: Any = None,
               destination: Any = None) -> list[str]:
    """Радиус маршрута — на каждой бирже, где он есть. Возвращает, где поменялся.

    Задан только один конец — второй у каждой биржи остаётся её собственным.
    """
    given = {end: _radius(value) for end, value in
             (("origin", origin), ("destination", destination)) if value is not None}
    if not given:
        raise ConfigError("радиус — число миль")
    ends = {"origin": given.get("origin"), "destination": given.get("destination")}
    with EDITS:
        data = _read(search_path)
        changed = []
        sources = []
        for source in data.get("sources") or []:
            lanes = []
            for lane in source.get("lanes") or []:
                if str(lane.get("name") or "") == route:
                    own = _radius_of(lane)
                    # Конец, заданный штатами, кругом не правится: его круг накрывает штаты.
                    by_states = lane_states(lane)
                    lane = _with_radius(lane, {
                        end: (own.get(end) if end in by_states else None)
                        or ends[end] or own.get(end) or next(iter(given.values()))
                        for end in ("origin", "destination")})
                    changed.append(str(source.get("name") or source.get("slug") or ""))
                lanes.append(lane)
            sources.append({**source, "lanes": lanes})
        if not changed:
            raise ConfigError(f"маршрут «{route}» не нашёл")
        said = (f"{given['origin']} / {given['destination']} mi" if len(given) == 2 else
                ", ".join(f"{'откуда' if end == 'origin' else 'куда'} {miles} mi"
                          for end, miles in given.items()))
        _save(search_path, {**data, "sources": sources}, f"Радиус «{route}»: {said}")
    return changed


# ---------------------------------------------------------------- подробности

def _routes(data: Mapping[str, Any]) -> list[dict]:
    """Маршруты с их радиусами: одно имя на разных биржах — один маршрут."""
    found: dict[str, dict] = {}
    for source in data.get("sources") or []:
        if not source.get("enabled", True):
            continue
        for lane in source.get("lanes") or []:
            name = str(lane.get("name") or "")
            if not name:
                continue
            route = found.setdefault(name, {"name": name, "boards": [],
                                            "origin": None, "destination": None})
            route["boards"].append(str(source.get("name") or source.get("slug") or ""))
            for end, miles in _radius_of(lane).items():
                if route[end] is None and miles:
                    route[end] = miles
    return list(found.values())


def radius_of(lane: Mapping[str, Any]) -> dict:
    """Радиус одного лейна: {"origin": мили, "destination": мили} — что известно."""
    return _radius_of(lane)


def _radius_of(lane: Mapping[str, Any]) -> dict:
    ends: dict[str, int] = {}
    limits = lane.get("max_miles") or {}
    for end in ("origin", "destination"):
        if limits.get(end):
            ends[end] = int(limits[end])
    url = str(lane.get("url") or "")
    if url:
        for key, value in parse_qsl(urlsplit(url).query):
            if key in URL_RADIUS and value.isdigit():
                ends.setdefault(URL_RADIUS[key], int(value))
    for key, end in FILTER_RADIUS.items():
        value = (lane.get("filter") or {}).get(key)
        if isinstance(value, (int, float)) and value:
            ends.setdefault(end, int(value))
    for key, end in INDEX_RADIUS.items():
        value = (lane.get("filter") or {}).get(key)
        if isinstance(value, int) and 0 < value < len(ARRIVE_RADIUS_MILES):
            ends.setdefault(end, ARRIVE_RADIUS_MILES[value])
    return ends


def arrive_radius_index(miles: int) -> int:
    """Пункт списка Arrive, покрывающий нужный радиус (точнее отрежет сам бот)."""
    for index, option in enumerate(ARRIVE_RADIUS_MILES):
        if option >= miles:
            return index
    return len(ARRIVE_RADIUS_MILES) - 1


def route_radius(data: Mapping[str, Any], name: str) -> dict | None:
    """Радиус маршрута — как его показывает меню; None, если маршрута ещё нет."""
    for route in _routes(data):
        if route["name"] == name and route["origin"] and route["destination"]:
            return {"origin": route["origin"], "destination": route["destination"]}
    return None


def with_radius(lane: Mapping[str, Any], ends: Mapping[str, int]) -> dict:
    """Новая копия лейна с этим радиусом — на любой бирже."""
    return _with_radius(lane, ends)


def _with_radius(lane: Mapping[str, Any], ends: Mapping[str, int]) -> dict:
    """Новая копия лейна: радиус в поиске биржи и свой отсев по подсылу.

    У конца, заданного штатами, отсев по подсылу выключен (0): там отсев по штату.
    """
    by_states = lane_states(lane)
    limits = {end: (0 if end in by_states else miles) for end, miles in ends.items()}
    updated = {**dict(lane), "max_miles": limits}
    url = str(lane.get("url") or "")
    if url:
        parts = urlsplit(url)
        params = [(key, str(ends[URL_RADIUS[key]]) if key in URL_RADIUS else value)
                  for key, value in parse_qsl(parts.query, keep_blank_values=True)]
        updated["url"] = urlunsplit((parts.scheme, parts.netloc, parts.path,
                                     urlencode(params), parts.fragment))
    lane_filter = lane.get("filter")
    if isinstance(lane_filter, Mapping):
        # Echo и Emerge ищут штаты сами, подсыл им там не важен — лишь бы в пределах биржи.
        deadheads = {end: (min(miles, MAX_RADIUS) if end in by_states else miles)
                     for end, miles in ends.items()}
        updated["filter"] = {key: _radius_value(key, value, deadheads)
                             for key, value in lane_filter.items()}
    return updated


def _radius_value(key: str, value: Any, ends: Mapping[str, int]) -> Any:
    if key in FILTER_RADIUS:
        return ends[FILTER_RADIUS[key]]
    if key in INDEX_RADIUS:
        return arrive_radius_index(ends[INDEX_RADIUS[key]])
    return value


def _rule_value(key: str, value: Any):
    text = str(value).strip().lower()
    if key == "max_weight":
        # Вес пишут как «44,000», «44 000» или «44000 lb» — запятая тут разделяет тысячи.
        text = re.sub(r"[,\s_]|lbs?$", "", text)
    else:
        text = text.replace(",", ".")
    try:
        number = float(text or 0)
    except ValueError as exc:
        raise ConfigError(f"{RULE_NAMES[key]}: нужно число") from exc
    if key == "max_weight":
        if not 0 <= number <= MAX_WEIGHT_LIMIT:
            raise ConfigError(f"вес — от 0 до {MAX_WEIGHT_LIMIT:,} lb (0 — без ограничения)")
        return int(number)
    if not 0 <= number <= MAX_RATE:
        raise ConfigError(f"{RULE_NAMES[key]}: от 0 до {MAX_RATE:g} (0 — выключено)")
    return round(number, 2)


def clean_radius(value: Any) -> int:
    """Радиус в милях из того, что прислали; не число или вне пределов — ConfigError."""
    return _radius(value)


def _radius(value: Any) -> int:
    try:
        miles = int(float(str(value).strip()))
    except ValueError as exc:
        raise ConfigError("радиус — число миль") from exc
    if not MIN_RADIUS <= miles <= MAX_RADIUS:
        raise ConfigError(f"радиус — от {MIN_RADIUS} до {MAX_RADIUS} миль")
    return miles


def _shown(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _read(search_path: Path) -> dict:
    try:
        data = json.loads(Path(search_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"search.json не читается: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("search.json: ожидался объект")
    return data


def save_config(search_path: Path, data: Mapping[str, Any], reason: str) -> None:
    """Записать search.json целиком: снимок для отката и атомарная запись."""
    _save(search_path, data, reason)


def _save(search_path: Path, data: Mapping[str, Any], reason: str) -> None:
    history.snapshot(Path(search_path), reason)
    target = Path(search_path)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, target)
