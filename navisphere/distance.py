"""Расстояние до точки лейна.

Биржи ищут не по городу, а по кругу вокруг него, и пишут в строке, насколько
груз далёк от этой точки. По этому числу и отсекаем чужие регионы.
"""

from __future__ import annotations

import logging
import re

from .loads import Load
from .search_config import Lane
from .state_areas import in_states

LOG = logging.getLogger(__name__)


# «Wheeling, IL (10mi)», «galesburg, MI ( 130 mi)» — сколько миль от точки лейна.
LANE_MILES_RE = re.compile(r"\(\s*([\d,]+)\s*mi\s*\)", re.I)


def lane_miles(text: str) -> int | None:
    """Расстояние до точки лейна, как его пишет сайт в ячейке."""
    match = LANE_MILES_RE.search(text or "")
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:  # pragma: no cover — regex пропускает только цифры
        return None


def keep_near_lane(loads: list[Load], limit: int, lane: Lane) -> list[Load]:
    """Отсекает грузы, у которых конец маршрута слишком далеко от точки лейна.

    Сайт ищет в радиусе вокруг города, поэтому в «Dallas → Mundelein» попадают
    грузы в Мичиган и Индиану. Строка груза сама говорит, сколько миль до точки
    поиска, — по этому числу и судим. У лейна может быть свой радиус на каждый
    конец (`max_miles`): чикагский конец обычно уже техасского. Груз без числа
    оставляем: разметка могла поменяться, и молча перестать слать всё — хуже.
    """
    loads = keep_in_states(loads, lane)
    ends = {end: int(lane.max_miles.get(end, limit))
            for end in ("origin", "destination")}
    if not any(value > 0 for value in ends.values()):
        return loads

    kept, skipped = [], 0
    for load in loads:
        distances = {"origin": lane_miles(load.origin),
                     "destination": lane_miles(load.destination)}
        too_far = any(ends[end] > 0 and miles is not None and miles > ends[end]
                      for end, miles in distances.items())
        if too_far:
            skipped += 1
        else:
            kept.append(load)

    if skipped:
        LOG.debug("Лейн «%s»: отсеяно %s груз(ов) дальше %s миль от точки поиска",
                 lane.name, skipped, _limits_text(ends))
    return kept


def keep_in_states(loads: list[Load], lane: Lane) -> list[Load]:
    """Конец лейна задан штатами — грузы из других штатов отсеиваются.

    CH и Uber ищут кругом, накрывающим выбранные штаты, и присылают и соседние.
    """
    states = dict(lane.states or {})
    if not states:
        return loads
    kept = [load for load in loads
            if all(in_states(getattr(load, end), codes) for end, codes in states.items())]
    if len(kept) < len(loads):
        LOG.debug("Лейн «%s»: отсеяно %s груз(ов) не из выбранных штатов",
                  lane.name, len(loads) - len(kept))
    return kept


def _limits_text(ends: dict) -> str:
    """«250» или «откуда 250, куда 125» — чтобы в логе было видно, что сработало."""
    if ends["origin"] == ends["destination"]:
        return str(ends["origin"])
    return f"откуда {ends['origin']}, куда {ends['destination']}"
