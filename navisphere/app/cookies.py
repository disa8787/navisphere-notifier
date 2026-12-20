"""Браузер программы помнит входы и после перезапуска.

Сессионные куки WebView2 стирает при закрытии, а вход C.H. Robinson держится именно на
них: без этого CH просил бы войти после каждого запуска. Обычный Chrome в режиме
«продолжить с того же места» хранит такие куки на диске — здесь то же самое делает
программа: раз в минуту просит браузер сделать сессионные куки постоянными. Они остаются
в зашифрованном хранилище самого браузера: наружу ничего не копируется и не читается.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

LOG = logging.getLogger(__name__)

EVERY_SECONDS = 60
KEEP_DAYS = 30


class SessionCookieKeeper:
    """Работает короткими шагами в потоке окна: запрос куки асинхронный."""

    def __init__(self, manager: Callable[[], object | None], expires: Callable[[], object], *,
                 every: float = EVERY_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._manager = manager
        self._expires = expires
        self._every = every
        self._clock = clock
        self._task = None
        self._owner = None
        self._asked_at: float | None = None

    def tick(self, *, force: bool = False) -> int:
        """Один шаг. Возвращает, сколько куки стали постоянными за этот шаг."""
        if self._task is not None:
            return self._collect()
        due = (self._asked_at is None or force
               or self._clock() - self._asked_at >= self._every)
        if not due:
            return 0
        manager = self._manager()
        if manager is None:
            return 0
        self._asked_at = self._clock()
        self._owner = manager
        self._task = manager.GetCookiesAsync("")
        return 0

    def _collect(self) -> int:
        task = self._task
        if not task.IsCompleted:
            return 0
        self._task = None
        if task.IsFaulted or task.IsCanceled:
            LOG.debug("Браузер не отдал список куки")
            return 0
        made = 0
        for cookie in task.Result:
            if cookie.IsSession:
                cookie.Expires = self._expires()
                self._owner.AddOrUpdateCookie(cookie)
                made += 1
        if made:
            LOG.debug("Сессионных куки стало постоянными: %s", made)
        return made
