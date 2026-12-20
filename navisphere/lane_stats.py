"""Сколько грузов на каждом направлении поиска — по последнему чтению каждой биржи.

Счёт по бирже целиком уже есть («грузов на биржах»), а человеку интересно и где именно:
на «Dallas → Mundelein» двенадцать грузов, а на обратном — ни одного. Каждый груз
помечен своим направлением (`Load.lane`), так что счёт ведётся прямо по прочитанному.

Новое чтение биржи заменяет прошлое целиком: ушедший с борда груз из счёта пропадает.
Направление, которое в этот раз не прочиталось, держит прошлое число — иначе сбой
выглядел бы как пустой борт.
"""

from __future__ import annotations

import copy
import threading
import time
from typing import Callable, Iterable

from .loads import Load
from .rules import rate_per_mile


class LaneStats:
    """Счёт по направлениям для статистики в меню (пишется в status.json)."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._boards: dict[str, dict] = {}

    def note(self, board: str, loads: Iterable[Load], *, broken: Iterable[str] = ()) -> None:
        """Биржа прочиталась: её грузы по направлениям. `broken` — не прочитанные направления."""
        counted: dict[str, dict] = {}
        for load in loads:
            lane = counted.setdefault(load.lane or "", {"loads": 0, "best_rpm": 0.0})
            lane["loads"] += 1
            lane["best_rpm"] = max(lane["best_rpm"], round(rate_per_mile(load) or 0.0, 2))
        unread = sorted({str(name) for name in broken})
        with self._lock:
            before = (self._boards.get(board) or {}).get("lanes") or {}
            kept = {name: dict(before[name]) for name in unread if name in before}
            self._boards[board] = {"at": self._clock(), "lanes": {**counted, **kept},
                                   "broken": unread}

    def snapshot(self) -> dict:
        """Копия: {биржа: {"at", "lanes": {направление: {"loads", "best_rpm"}}, "broken"}}."""
        with self._lock:
            return copy.deepcopy(self._boards)
