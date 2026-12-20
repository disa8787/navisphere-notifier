"""Сколько раз за минуту прочиталась каждая биржа — чтобы было видно, что поиск идёт.

21.11.2026 биржи читались раз в 3 секунды, но фоновые чтения в журнал не пишутся
(иначе он крутился бы за час), а вкладки браузера при чтении через запросы не
меняются. Со стороны казалось, что ищется одна Uber. Теперь раз в минуту в журнале
есть строка со счётом по каждой бирже, а меню показывает «N раз в минуту, M с назад».
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable, Iterable

WINDOW_SECONDS = 60.0


class BoardReads:
    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._reads: dict[str, deque] = {}
        self._lock = threading.Lock()

    def read(self, board: str) -> None:
        """Биржа прочиталась (хоть одно направление)."""
        now = self._clock()
        with self._lock:
            moments = self._reads.setdefault(board, deque())
            moments.append(now)
            _drop_old(moments, now)

    def snapshot(self) -> dict[str, dict]:
        """{биржа: {"at": когда последний раз, "per_min": сколько за минуту}}."""
        now = self._clock()
        with self._lock:
            result = {}
            for board, moments in self._reads.items():
                _drop_old(moments, now, keep_last=True)
                recent = sum(1 for moment in moments if now - moment <= WINDOW_SECONDS)
                result[board] = {"at": moments[-1] if moments else None, "per_min": recent}
            return result

    def line(self, boards: Iterable[str]) -> str:
        """«За минуту прочитано: C.H. Robinson 20, Uber Freight 26, Echo 0»."""
        counts = self.snapshot()
        parts = [f"{board} {counts.get(board, {}).get('per_min', 0)}" for board in boards]
        return "За минуту прочитано: " + ", ".join(parts)


def _drop_old(moments: deque, now: float, *, keep_last: bool = True) -> None:
    while len(moments) > (1 if keep_last else 0) and now - moments[0] > WINDOW_SECONDS:
        moments.popleft()
