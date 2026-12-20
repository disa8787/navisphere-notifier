"""Какое направление биржи не читается — по имени и без потопа в журнале.

21.11.2026 одно направление Arrive падало на каждом чтении, раз в 3 секунды, а в
журнале было только «направление не прочиталось» — без имени, сотни раз подряд.
Теперь первая ошибка пишется с именем направления, повтор — раз в 10 минут со
счётом, а когда направление снова прочиталось, об этом тоже есть строка.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable

REPEAT_SECONDS = 10 * 60


@dataclass(frozen=True)
class _Trouble:
    since: float
    told: float
    count: int


class LaneTrouble:
    def __init__(self, *, repeat_seconds: float = REPEAT_SECONDS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.repeat_seconds = float(repeat_seconds)
        self._clock = clock
        self._troubles: dict[tuple[str, str], _Trouble] = {}
        self._lock = threading.Lock()

    def failed(self, board: str, lane: str, reason: str) -> str | None:
        """Строка для журнала об ошибке направления или None, если о ней уже писали."""
        now = self._clock()
        title = _title(board, lane)
        with self._lock:
            known = self._troubles.get((board, lane))
            if known is None:
                self._troubles[(board, lane)] = _Trouble(since=now, told=now, count=1)
                return f"{title} не прочиталось: {reason}"
            count = known.count + 1
            if now - known.told < self.repeat_seconds:
                self._troubles[(board, lane)] = _Trouble(known.since, known.told, count)
                return None
            self._troubles[(board, lane)] = _Trouble(known.since, now, count)
            minutes = max(1, round((now - known.since) / 60))
            return f"{title} не читается уже {minutes} мин (ошибок подряд: {count}): {reason}"

    def recovered(self, board: str, lanes: Iterable[str]) -> list[str]:
        """Строки о направлениях, которые снова прочитались после ошибок."""
        lines = []
        with self._lock:
            for lane in lanes:
                if self._troubles.pop((board, lane), None) is not None:
                    lines.append(f"{_title(board, lane)} снова читается")
        return lines

    def broken(self, board: str) -> list[str]:
        """Направления биржи, которые сейчас не читаются."""
        with self._lock:
            return [lane for name, lane in self._troubles if name == board]


def _title(board: str, lane: str) -> str:
    return f"{board}: направление «{lane}»" if lane else f"{board}: направление"
