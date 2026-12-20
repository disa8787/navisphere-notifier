"""Смена способа брони («Contact CHR» ↔ «Online only») — только настоящая, не «скачущая».

21.11.2026 в 00:42 статус груза #576150383 менялся на каждом чтении, раз в 3 секунды,
и в чат ушло пять сообщений подряд. Теперь смена засчитывается, когда новое значение
пришло два чтения подряд, а об одном грузе статус приходит не чаще раза в 15 минут:
следующие смены в это время запоминаются молча.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Iterable

CONFIRM_READS = 2
COOLDOWN_SECONDS = 15 * 60


class StatusWatch:
    def __init__(self, *, confirm_reads: int = CONFIRM_READS,
                 cooldown_seconds: float = COOLDOWN_SECONDS,
                 clock: Callable[[], float] = time.time) -> None:
        self.confirm_reads = max(1, int(confirm_reads))
        self.cooldown_seconds = float(cooldown_seconds)
        self._clock = clock
        self._pending: dict[str, tuple[str, int]] = {}
        self._told: dict[str, float] = {}
        self._lock = threading.Lock()

    def configure(self, *, confirm_reads: int | None = None,
                  cooldown_minutes: int | None = None) -> None:
        """Настройки из меню («Уведомления»). None — оставить как есть."""
        with self._lock:
            if confirm_reads is not None:
                self.confirm_reads = max(1, int(confirm_reads))
            if cooldown_minutes is not None:
                self.cooldown_seconds = max(0, int(cooldown_minutes)) * 60.0

    def settle(self, changed: Iterable[tuple], read_keys: Iterable[str]) -> tuple[list, list]:
        """Делит смены статуса этого чтения.

        :param changed: пары (груз, прежний тип брони) — что отличается от памяти.
        :param read_keys: ключи всех грузов этого чтения: у кого статус вернулся к
            прежнему, ожидание подтверждения сбрасывается.
        :return: (о чём сказать, что запомнить молча). Остальное ждёт подтверждения.
        """
        now = self._clock()
        tell: list = []
        quiet: list = []
        with self._lock:
            changed = list(changed)
            moving = {load.key for load, _was in changed}
            for key in set(read_keys) - moving:
                self._pending.pop(key, None)
            for load, was in changed:
                key, kind = load.key, load.kind
                seen_kind, count = self._pending.get(key, ("", 0))
                count = count + 1 if seen_kind == kind else 1
                if count < self.confirm_reads:
                    self._pending[key] = (kind, count)
                    continue
                self._pending.pop(key, None)
                if now - self._told.get(key, float("-inf")) < self.cooldown_seconds:
                    quiet.append(load)
                    continue
                self._told[key] = now
                tell.append((load, was))
            self._forget_old(now)
        return tell, quiet

    def _forget_old(self, now: float) -> None:
        stale = [key for key, at in self._told.items() if now - at >= self.cooldown_seconds]
        for key in stale:
            del self._told[key]
