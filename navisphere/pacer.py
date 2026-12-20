"""Пауза для биржи, которая просит обращаться реже (HTTP 429).

Бот опрашивает биржи цикл за циклом, без перерыва. Если биржа ответила 429,
долбить её дальше — верный путь к блокировке аккаунта. Поэтому именно эта
биржа отдыхает: минуту, при повторе — дольше (до 15 минут). Остальные биржи
читаются как обычно, а удачное чтение снимает счётчик.

Кроме паузы биржа запоминает свой темп: попросила реже — дальше её читают вдвое реже
(до раза в 30 с), и так полчаса. Иначе после минуты отдыха бот снова читал бы её с той же
частотой и снова получал 429: 18.11 CH так простаивал большую часть ночи.
"""

from __future__ import annotations

import threading
import time

FIRST_PAUSE_SECONDS = 60
MAX_PAUSE_SECONDS = 15 * 60
# Выученный темп: первое «реже» без своего темпа — раз в 2 с, дальше вдвое, но не реже 30 с.
MIN_LEARNED_SECONDS = 2.0
MAX_LEARNED_SECONDS = 30.0
# Столько без «реже» — темп снова вдвое быстрее (до безопасного).
RELAX_SECONDS = 30 * 60


class BoardPacer:
    """Помнит, какая биржа до какого момента отдыхает. Потокобезопасен."""

    def __init__(self) -> None:
        self._until: dict[str, float] = {}
        self._streak: dict[str, int] = {}
        self._read_at: dict[str, float] = {}
        # Выученный темп биржи (с между чтениями) и когда он менялся.
        self._pace: dict[str, float] = {}
        self._pace_at: dict[str, float] = {}
        self._floor: dict[str, float] = {}
        self._lock = threading.Lock()

    def due(self, slug: str, every: float, *, now: float | None = None) -> bool:
        """Пора ли читать биржу, у которой свой минимальный интервал (`every`, с)."""
        if every <= 0:
            return True
        moment = time.time() if now is None else now
        with self._lock:
            last = self._read_at.get(slug)
            return last is None or moment - last >= every

    def started(self, slug: str, *, now: float | None = None) -> None:
        with self._lock:
            self._read_at[slug] = time.time() if now is None else now

    def pace(self, slug: str, *, floor: float = 0.0, now: float | None = None) -> float:
        """Не чаще чем раз во столько секунд можно читать биржу.

        :param floor: безопасный темп биржи без всяких отказов.
        """
        moment = time.time() if now is None else now
        with self._lock:
            self._floor[slug] = floor
            learned = self._pace.get(slug, 0.0)
            while learned and moment - self._pace_at.get(slug, moment) >= RELAX_SECONDS:
                learned = learned / 2 if learned / 2 > max(floor, MIN_LEARNED_SECONDS) else 0.0
                self._pace_at[slug] = self._pace_at.get(slug, moment) + RELAX_SECONDS
            if learned:
                self._pace[slug] = learned
            else:
                self._pace.pop(slug, None)
                self._pace_at.pop(slug, None)
            return max(floor, learned)

    def resting(self, slug: str, *, now: float | None = None) -> float:
        """Сколько секунд бирже ещё отдыхать (0 — можно читать)."""
        moment = time.time() if now is None else now
        with self._lock:
            return max(0.0, self._until.get(slug, 0.0) - moment)

    def slowed(self, slug: str, *, now: float | None = None) -> int:
        """Биржа ответила 429: назначает паузу и возвращает её длину в секундах."""
        moment = time.time() if now is None else now
        with self._lock:
            streak = self._streak.get(slug, 0) + 1
            self._streak[slug] = streak
            pause = min(FIRST_PAUSE_SECONDS * 2 ** (streak - 1), MAX_PAUSE_SECONDS)
            self._until[slug] = moment + pause
            current = max(self._pace.get(slug, 0.0), self._floor.get(slug, 0.0))
            self._pace[slug] = min(MAX_LEARNED_SECONDS, max(MIN_LEARNED_SECONDS, current * 2))
            self._pace_at[slug] = moment
            return int(pause)

    def fine(self, slug: str, *, now: float | None = None) -> None:
        """Биржа прочиталась — следующая 429 снова начнётся с минуты.

        Пауза, назначенная в этом же чтении (часть направлений ответила 503),
        остаётся: удачные направления её не отменяют.
        """
        moment = time.time() if now is None else now
        with self._lock:
            if self._until.get(slug, 0.0) > moment:
                return
            self._streak.pop(slug, None)
            self._until.pop(slug, None)

    def clear(self) -> None:
        with self._lock:
            self._streak.clear()
            self._until.clear()
            self._read_at.clear()
            self._pace.clear()
            self._pace_at.clear()
            self._floor.clear()


PACER = BoardPacer()
