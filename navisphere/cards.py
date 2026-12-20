"""Карточки грузов в памяти: одна и та же карточка не запрашивается каждый цикл.

Карточку (commodity, места, требования) бот берёт только для новых грузов. Но груз,
отсеянный правилами — тяжелее предела, дешевле порога, дальше радиуса, — так и
остаётся «новым»: его не присылают и не запоминают. Раньше бот каждый цикл заново
тянул такие карточки, по секунде на штуку. Теперь удачный ответ живёт в памяти
несколько часов; сбой не запоминается — его спросят снова.
"""

from __future__ import annotations

import threading
import time
from typing import Any

TTL_SECONDS = 6 * 60 * 60
LIMIT = 3000


class CardCache:
    """Потокобезопасная память карточек: биржи читаются одновременно."""

    def __init__(self, *, ttl_seconds: int = TTL_SECONDS, limit: int = LIMIT) -> None:
        self.ttl_seconds = ttl_seconds
        self.limit = limit
        self._items: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, *, now: float | None = None) -> Any | None:
        moment = time.time() if now is None else now
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            if moment - item[0] > self.ttl_seconds:
                del self._items[key]
                return None
            return item[1]

    def put(self, key: str, value: Any, *, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        with self._lock:
            self._items[key] = (moment, value)
            extra = len(self._items) - self.limit
            if extra > 0:
                oldest = sorted(self._items, key=lambda name: self._items[name][0])[:extra]
                for name in oldest:
                    del self._items[name]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


CACHE = CardCache()

# Карточки новых грузов берём по нескольку сразу: по одной каждая задерживала
# уведомление о всех новых грузах направления.
CARD_THREADS = 6


def fill_in(loads: list, pick, read) -> list:
    """Новая копия списка, где у выбранных грузов (`pick` — индексы) карточка дочитана.

    `read(load)` — дочитать один груз; ошибки он гасит сам.
    """
    chosen = list(pick)
    if not chosen:
        return list(loads)
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    result = list(loads)
    with ThreadPoolExecutor(max_workers=min(CARD_THREADS, len(chosen)),
                            thread_name_prefix="card") as pool:
        for index, filled in zip(chosen, pool.map(lambda i: read(loads[i]), chosen)):
            result[index] = filled
    return result
