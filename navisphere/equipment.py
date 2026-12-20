"""Тип трейлера и максимальный вес — у каждого направления свои.

Человек выбирает у маршрута «Dry Van + Reefer, до 44 000 lb», а каждая биржа ждёт своего
(разведка 22.11 по их же скриптам):

| Биржа  | Как                     | Dry Van        | Reefer        | Flatbed  | Power Only |
|--------|-------------------------|----------------|---------------|----------|------------|
| Uber   | trailerType, списком    | VAN            | REFRIGERATED  | FLAT_BED | POWER_ONLY |
| Emerge | equipmentTypes, номера  | 6 (+9 V or R)  | 3 (+9)        | 1        | 11         |
| Arrive | EquipmentTypes, коды    | V              | R             | F        | PO         |
| CH     | mode, один код          | V              | R             | F        | H          |
| Echo   | truckType, один тип     | Van            | Reefer        | Flatbed  | Power Only |

CH и Echo в одном поиске знают только один тип. Несколько у CH — поиск без типа, лишнее
отсеивает бот по типу груза; у Echo — запрос на каждый тип (`truckTypes`). Вес: CH и Uber —
`weightMax` в ссылке, Arrive — `Weight`; Emerge и Echo вес не фильтруют — отсеивает бот
(`Rules.routes`).

Выбор хранится у каждого лейна маршрута: `"trailers": [...]`, `"max_weight": N` (0 или нет
поля — общий вес из правил). У маршрута без выбора всё как было: фургон.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import ConfigError

TRAILERS = ("van", "reefer", "flatbed", "power_only")
LABELS = {"van": "Dry Van", "reefer": "Reefer", "flatbed": "Flatbed", "power_only": "Power Only"}
DEFAULT_TRAILERS = ("van",)
MAX_WEIGHT_LIMIT = 80_000
KG_IN_LB = 2.20462

CH_MODE = {"van": "V", "reefer": "R", "flatbed": "F", "power_only": "H"}
UBER_TYPES = {"van": "VAN", "reefer": "REFRIGERATED", "flatbed": "FLAT_BED",
              "power_only": "POWER_ONLY"}
EMERGE_IDS = {"van": (6, 9), "reefer": (3, 9), "flatbed": (1,), "power_only": (11,)}
ARRIVE_CODES = {"van": "V", "reefer": "R", "flatbed": "F", "power_only": "PO"}
ECHO_TYPES = {"van": "Van", "reefer": "Reefer", "flatbed": "Flatbed", "power_only": "Power Only"}

WEIGHT = re.compile(r"^\s*([\d\s,._]+?)\s*(kg|кг|lbs?|фунт\w*)?\s*$", re.I)


@dataclass(frozen=True)
class RouteFilter:
    """Что ищет направление: типы трейлера и вес (0 — общий из правил)."""

    trailers: frozenset = frozenset(DEFAULT_TRAILERS)
    max_weight: int = 0


# ------------------------------------------------------------------ ввод

def clean_trailers(raw: Any) -> tuple[str, ...]:
    """Выбранные типы в порядке TRAILERS. Пусто или незнакомый тип — ConfigError."""
    chosen = {str(item).strip().lower() for item in (raw or []) if str(item).strip()}
    unknown = chosen - set(TRAILERS)
    if unknown or not chosen:
        raise ConfigError("тип трейлера: выберите хотя бы один из "
                          + ", ".join(LABELS[kind] for kind in TRAILERS))
    return tuple(kind for kind in TRAILERS if kind in chosen)


def clean_weight(raw: Any) -> int:
    """Вес в фунтах: «44,000», «44000 lb», «20000 kg» (→ фунты). 0 — общий из правил."""
    match = WEIGHT.match(str(raw if raw is not None else ""))
    if not match:
        raise ConfigError("вес — число фунтов (lb) или килограммов (kg), 0 — общий")
    try:
        number = float(re.sub(r"[\s,_]", "", match.group(1)))
    except ValueError as exc:
        raise ConfigError("вес — число фунтов (lb) или килограммов (kg), 0 — общий") from exc
    unit = (match.group(2) or "").lower()
    pounds = int(round(number * KG_IN_LB)) if unit in ("kg", "кг") else int(round(number))
    if not 0 <= pounds <= MAX_WEIGHT_LIMIT:
        raise ConfigError(f"вес — от 0 до {MAX_WEIGHT_LIMIT:,} lb".replace(",", " "))
    return pounds


def route_filter_of(lane: Mapping[str, Any]) -> RouteFilter | None:
    """Выбор направления из лейна; не выбирали — None (действует как было)."""
    if "trailers" not in lane and not lane.get("max_weight"):
        return None
    try:
        trailers = clean_trailers(lane.get("trailers") or DEFAULT_TRAILERS)
        weight = clean_weight(lane.get("max_weight") or 0)
    except ConfigError:
        return None
    return RouteFilter(frozenset(trailers), weight)


# ------------------------------------------------------------------ в поиск биржи

def board_kind(source: Mapping[str, Any]) -> str:
    kind = str((source.get("graphql") or {}).get("kind") or "").lower()
    if kind in ("ch", "uber", "emerge", "echo"):
        return kind
    if source.get("lane_filter") is not None:
        return "arrive"
    return "uber" if "uber.com" in str(source.get("find_loads_url") or "") else "ch"


def with_filters(source: Mapping[str, Any], lane: Mapping[str, Any],
                 trailers: Iterable[str], max_weight: int) -> dict:
    """Новая копия лейна: выбор записан, и поиск биржи ищет именно это."""
    kinds = clean_trailers(trailers)
    weight = clean_weight(max_weight)
    updated = {**dict(lane), "trailers": list(kinds)}
    if weight:
        updated["max_weight"] = weight
    else:
        updated.pop("max_weight", None)
    board = board_kind(source)
    if updated.get("url") and board in ("ch", "uber"):
        updated["url"] = _url_with(str(updated["url"]), board, kinds, weight)
    if isinstance(updated.get("filter"), Mapping):
        updated["filter"] = _filter_with(dict(updated["filter"]), board, kinds, weight)
    return updated


def _url_with(url: str, board: str, kinds: tuple[str, ...], weight: int) -> str:
    parts = urlsplit(url)
    params = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
              if key not in ("mode", "trailerType") and not (weight and key == "weightMax")]
    if board == "ch" and len(kinds) == 1:
        params.append(("mode", CH_MODE[kinds[0]]))
    if board == "uber":
        params.append(("trailerType", ",".join(UBER_TYPES[kind] for kind in kinds)))
    if weight:
        params.append(("weightMax", str(weight)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _filter_with(lane_filter: dict, board: str, kinds: tuple[str, ...], weight: int) -> dict:
    if board == "emerge":
        lane_filter["equipmentTypes"] = sorted({number for kind in kinds
                                                for number in EMERGE_IDS[kind]})
    elif board == "arrive":
        lane_filter["EquipmentTypes"] = [ARRIVE_CODES[kind] for kind in kinds]
        if weight:
            lane_filter["Weight"] = {"min": 0, "max": weight}
    elif board == "echo":
        names = [ECHO_TYPES[kind] for kind in kinds]
        lane_filter["truckType"] = names[0]
        if len(names) > 1:
            lane_filter["truckTypes"] = names
        else:
            lane_filter.pop("truckTypes", None)
    return lane_filter


# ------------------------------------------------------------------ что пришло

def kinds_of(text: Any) -> set[str]:
    """Типы трейлера по строке груза: «Van», «V R», «VR», «Reefer 53'», «PO». Пусто — неизвестно."""
    upper = str(text or "").upper()
    words = set(re.split(r"[\s,/;|()]+", upper))
    found = set()
    if "VAN" in upper or words & {"V", "VR", "DRY"}:
        found.add("van")
    if "REEFER" in upper or "REFRIGERATED" in upper or words & {"R", "VR"}:
        found.add("reefer")
    if "FLAT" in upper or "F" in words:
        found.add("flatbed")
    if "POWER" in upper or words & {"PO", "H"}:
        found.add("power_only")
    return found
