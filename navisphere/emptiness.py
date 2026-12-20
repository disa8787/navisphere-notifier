"""Наблюдение за источниками, которые перестали отдавать грузы.

Один пустой опрос — это норма: ночью у биржи может не быть ни одного подходящего
груза. А вот пустота, которая держится полчаса, обычно значит поломку: разлогин,
изменившаяся разметка, слетевшие фильтры. Про такое надо сказать в чат.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Iterable, Mapping

LOG = logging.getLogger(__name__)

DEFAULT_QUIET_MINUTES = 15
# Сколько секунд биржа должна не читаться подряд, чтобы написать «не ищет».
FAIL_ALERT_SECONDS = 60


@dataclass
class FailWatch:
    """Помнит, с какого момента каждая биржа не читается подряд."""

    after_seconds: float = FAIL_ALERT_SECONDS
    # Биржа → с какого момента не читается.
    since: dict[str, float] = field(default_factory=dict)

    def update(self, failed: Iterable[str], *, idle: Iterable[str] = (),
               now: float | None = None) -> tuple[str, ...]:
        """Принимает непрочитанные в этом цикле и возвращает тех, о ком пора сказать.

        :param idle: не читались, но и не падали (ждут своего интервала, ещё читаются
            в фоне) — их отсчёт не сбрасываем.
        """
        moment = time.time() if now is None else now
        broken = tuple(dict.fromkeys(failed))
        keep = set(broken) | set(idle)
        for name in list(self.since):
            if name not in keep:
                self.since.pop(name, None)          # прочиталась — наладилось
        for name in broken:
            self.since.setdefault(name, moment)
        return tuple(name for name in broken if moment - self.since[name] >= self.after_seconds)


@dataclass
class EmptyWatch:
    """Помнит, с какого момента каждый источник молчит."""

    quiet_minutes: int = DEFAULT_QUIET_MINUTES
    # Источник → когда он замолчал.
    since: dict[str, float] = field(default_factory=dict)
    # Про что уже сообщили: второй раз об одном и том же не пишем.
    told: set[str] = field(default_factory=set)

    def update(self, counts: Mapping[str, int], *, now: float | None = None,
               failed: Iterable[str] = ()) -> tuple[str, ...]:
        """Принимает «источник → сколько грузов» и возвращает тех, кто замолчал.

        :param failed: источники, которые в этом цикле не прочитались. Про них
            бот уже пишет отдельно, и считать их молчаливыми незачем.
        """
        moment = time.time() if now is None else now
        broken = set(failed)
        silent: list[str] = []

        for name, count in counts.items():
            if count > 0 or name in broken:
                self.since.pop(name, None)
                self.told.discard(name)
                continue

            started = self.since.setdefault(name, moment)
            if self.quiet_minutes <= 0 or name in self.told:
                continue
            if moment - started >= self.quiet_minutes * 60:
                self.told.add(name)
                silent.append(name)

        # Источник исчез из конфига — забудем и про него.
        for name in list(self.since):
            if name not in counts:
                self.since.pop(name, None)
                self.told.discard(name)

        return tuple(silent)


def silence_message(names: Iterable[str], quiet_minutes: int) -> str:
    """Текст для чата: что молчит и что с этим делать."""
    listed = ", ".join(names)
    return (
        f"{listed}: 0 грузов уже {quiet_minutes} минут подряд.\n\n"
        "Обычно это значит, что сайт перестал пускать или сбросились фильтры. "
        "Откройте его в браузере, где работает бот, и проверьте, что вы вошли и "
        "выдача на месте."
    )
