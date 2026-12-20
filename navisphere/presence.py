"""Груз пропал с борда и вернулся — его надо прислать снова.

Брокеры снимают груз с борда и через какое-то время выкладывают обратно — с тем же
номером или с новым. Память о показанных грузах живёт днями, поэтому раньше такой
груз молча считался «уже показанным». Теперь бот следит, какие грузы сейчас лежат
в выдаче каждого направления. Груз считается пропавшим только если его направление
прочиталось успешно, а груза в нём нет: сбой чтения — не повод думать, что груз
исчез. Вернулся после отсутствия не короче `after` секунд — приходит заново.

Состояние держится в памяти: после перезапуска бот сначала заново видит выдачу и
ничего не считает вернувшимся.
"""

from __future__ import annotations

import threading
import time
from typing import Iterable

from .loads import Load

# Сколько успешных чтений подряд груза не должно быть: одно — может быть мигание.
MIN_ABSENT_READS = 2


class Presence:
    """Что лежит в выдаче каждого направления каждой биржи. Потокобезопасна."""

    def __init__(self) -> None:
        self._lanes: dict[tuple[str, str], set[str]] = {}
        # Пропавшие: имя → с какого момента нет, сколько чтений подряд нет, где было.
        self._gone: dict[str, _Gone] = {}
        self._lock = threading.Lock()

    def returned(self, load: Load, *, after: float, now: float | None = None) -> float:
        """Сколько секунд груз отсутствовал, если он вернулся после `after` и дольше; иначе 0."""
        if after <= 0:
            return 0.0
        moment = time.time() if now is None else now
        with self._lock:
            for name in load.keys():
                gone = self._gone.get(name)
                if gone and gone.reads >= MIN_ABSENT_READS and moment - gone.since >= after:
                    return moment - gone.since
        return 0.0

    def update(self, slug: str, lanes_read: Iterable[str], loads: Iterable[Load], *,
               now: float | None = None) -> None:
        """Направления `lanes_read` биржи `slug` прочитались успешно — вот их выдача."""
        moment = time.time() if now is None else now
        read = set(lanes_read)
        current: dict[str, set[str]] = {lane: set() for lane in read}
        for load in loads:
            if load.lane in current:
                current[load.lane].update(load.keys())
        with self._lock:
            now_names = set().union(*current.values()) if current else set()
            # Что лежит в направлениях, которые сейчас не читались, — не пропало.
            elsewhere = set().union(*(names for (board, lane), names in self._lanes.items()
                                      if board == slug and lane not in read))
            for lane in read:
                for name in self._lanes.get((slug, lane), set()) - now_names - elsewhere:
                    gone = self._gone.setdefault(name, _Gone(since=moment, slug=slug))
                    gone.lanes.add(lane)
            # Каждое успешное чтение «его» направления без груза — ещё одно отсутствие.
            for name, gone in self._gone.items():
                if gone.slug == slug and gone.lanes & read and name not in now_names \
                        and name not in elsewhere:
                    gone.reads += 1
            for name in now_names:
                self._gone.pop(name, None)
            for lane, names in current.items():
                self._lanes[(slug, lane)] = names
            # Давно пропавшее помнить незачем: через сутки — забыть.
            for name in [name for name, gone in self._gone.items()
                         if moment - gone.since > 86_400]:
                self._gone.pop(name, None)

    def clear(self) -> None:
        with self._lock:
            self._lanes.clear()
            self._gone.clear()


class _Gone:
    __slots__ = ("since", "reads", "slug", "lanes")

    def __init__(self, *, since: float, slug: str) -> None:
        self.since = since
        self.reads = 0
        self.slug = slug
        self.lanes: set[str] = set()


PRESENCE = Presence()


def away_text(seconds: float) -> str:
    """«Снова на борде — груза не было 12 мин» (в уведомлении — со значком ♻️)."""
    minutes = int(seconds // 60)
    if minutes < 60:
        spent = f"{max(minutes, 1)} мин"
    else:
        spent = f"{minutes // 60} ч {minutes % 60} мин" if minutes % 60 else f"{minutes // 60} ч"
    return f"Снова на борде — груза не было {spent}"
