"""Сторож цикла: зависший цикл не держит бота бесконечно.

Всё, что бот ждёт по сети, ограничено по времени. Но если зависнет сама вкладка
Chrome (страница перестала отвечать посреди чтения), ожидание её ответа может
длиться сколько угодно. Сторож — отдельный поток: если цикл идёт дольше
положенного, он один раз зовёт лечение (сообщить в чат и перезапустить Chrome
бота). Перезапуск обрывает зависшее ожидание, и цикл заканчивается ошибкой, а
не стоит часами.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

LOG = logging.getLogger(__name__)

# Обычный цикл — секунды, первый после долгого перерыва — пара минут.
CYCLE_LIMIT_SECONDS = 8 * 60
CHECK_SECONDS = 15


class CycleWatchdog:
    """Замечает цикл, который идёт дольше `limit_seconds`, и один раз зовёт `on_stuck`."""

    def __init__(self, *, on_stuck: Callable[[], None],
                 limit_seconds: float = CYCLE_LIMIT_SECONDS,
                 check_seconds: float = CHECK_SECONDS) -> None:
        self.on_stuck = on_stuck
        self.limit_seconds = limit_seconds
        self.check_seconds = check_seconds
        self._started: float | None = None
        self._fired = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="cycle-watchdog",
                                        daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self.check_seconds * 4)

    def cycle_started(self) -> None:
        with self._lock:
            self._started = time.monotonic()
            self._fired = False

    def cycle_finished(self) -> None:
        with self._lock:
            self._started = None

    def _watch(self) -> None:
        while not self._stop.wait(self.check_seconds):
            with self._lock:
                started, fired = self._started, self._fired
                due = (started is not None and not fired
                       and time.monotonic() - started > self.limit_seconds)
                if due:
                    self._fired = True
            if not due:
                continue
            LOG.error("Цикл идёт дольше %s мин — похоже, Chrome завис", self.limit_seconds // 60)
            try:
                self.on_stuck()
            except Exception as exc:  # noqa: BLE001 — сторож живёт, даже если лечение не вышло
                LOG.error("Сторож не смог вылечить зависание: %s", exc)
