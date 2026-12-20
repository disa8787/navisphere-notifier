"""Общие правила бота поверх любых бирж.

У бирж разные фильтры: у одной есть ограничение веса, у другой нет. Правила здесь
действуют одинаково для всех, уже после того как груз прочитан. Если значение
неизвестно (вес не указан, ставки нет), груз оставляем: лучше прислать лишний,
чем молча потерять нужный.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Iterable, Mapping

from .equipment import kinds_of
from .errors import ConfigError
from .loads import Load

LOG = logging.getLogger(__name__)

NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([kK])?")
# Подсыл в скобках после города: «Joliet, IL (200 mi)».
DEADHEAD = re.compile(r"\s*\(\s*([\d,]+)\s*mi\s*\)", re.I)


def pounds(text: Any) -> int | None:
    """«44,000» / «13K» / «2.5K» → фунты. Непонятное — None."""
    match = NUMBER.search(str(text or ""))
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    if match.group(2):
        value *= 1000
    return int(round(value))


def dollars(text: Any) -> float | None:
    """«$2,450» / «лучшая ставка $1,112» → сумма. Без знака доллара — не ставка."""
    raw = str(text or "")
    if "$" not in raw:
        return None
    match = NUMBER.search(raw.split("$", 1)[1])
    return float(match.group(1).replace(",", "")) if match else None


def rate_per_mile(load: Load) -> float | None:
    """Ставка за милю, если известны и ставка, и мили."""
    rate = dollars(load.rate)
    miles = pounds(load.miles)  # те же числа с запятыми
    if not rate or not miles:
        return None
    return rate / miles


def deadhead_of(place: Any) -> int | None:
    """Порожний подсыл из «Joliet, IL (200 mi)». Нет скобок — None."""
    match = DEADHEAD.search(str(place or ""))
    return int(match.group(1).replace(",", "")) if match else None


def rate_with_deadhead(load: Load) -> float | None:
    """Ставка на каждую проеханную милю — вместе с порожним подсылом к погрузке.

    Без подсыла (или нулевого) это та же ставка за милю — повторять её незачем.
    """
    rate = dollars(load.rate)
    miles = pounds(load.miles)
    empty = deadhead_of(load.origin)
    if not rate or not miles or not empty:
        return None
    return rate / (miles + empty)


CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
# Что делать в тихие часы: ничего не присылать или только выгодные (🔥).
QUIET_SILENT = "silent"
QUIET_HOT_ONLY = "hot_only"
QUIET_MODES = (QUIET_SILENT, QUIET_HOT_ONLY)


@dataclass(frozen=True)
class QuietHours:
    """Тихие часы по часам этого компьютера. Конец раньше начала — значит через полночь."""

    enabled: bool = False
    start: str = "22:00"
    end: str = "07:00"
    mode: str = QUIET_HOT_ONLY

    @classmethod
    def parse(cls, raw: Mapping[str, Any] | None) -> "QuietHours":
        data = dict(raw or {})
        quiet = cls(enabled=bool(data.get("enabled", False)),
                    start=str(data.get("start") or cls.start).strip(),
                    end=str(data.get("end") or cls.end).strip(),
                    mode=str(data.get("mode") or cls.mode).strip())
        for clock in (quiet.start, quiet.end):
            if not CLOCK.match(clock):
                raise ConfigError(f"тихие часы: время «{clock}» — нужно ЧЧ:ММ, например 22:00")
        if quiet.mode not in QUIET_MODES:
            raise ConfigError("тихие часы: режим — «ничего» или «только 🔥»")
        return quiet

    def active(self, now: datetime) -> bool:
        if not self.enabled or self.start == self.end:
            return False
        minute = now.hour * 60 + now.minute
        start, end = (_minutes(self.start), _minutes(self.end))
        if start < end:
            return start <= minute < end
        return minute >= start or minute < end

    def as_dict(self) -> dict:
        return {"enabled": self.enabled, "start": self.start, "end": self.end,
                "mode": self.mode}


def _minutes(clock: str) -> int:
    hours, minutes = clock.split(":")
    return int(hours) * 60 + int(minutes)


@dataclass(frozen=True)
class Rules:
    """Что бот не присылает, на какой бы бирже груз ни нашёлся."""

    max_weight: int = 0
    min_rate_per_mile: float = 0.0
    # С какой ставки за милю груз считается выгодным и помечается 🔥. 0 — не помечать.
    hot_rate_per_mile: float = 0.0
    quiet: QuietHours = field(default_factory=QuietHours)
    # Свой вес и тип трейлера у направлений: {имя маршрута: equipment.RouteFilter}.
    routes: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Mapping[str, Any] | None,
              routes: Mapping[str, Any] | None = None) -> "Rules":
        data = dict(raw or {})
        try:
            max_weight = int(data.get("max_weight") or 0)
            min_rpm = float(data.get("min_rate_per_mile") or 0)
            hot_rpm = float(data.get("hot_rate_per_mile") or 0)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"filters: числа указаны неверно ({exc})") from exc
        if max_weight < 0 or min_rpm < 0 or hot_rpm < 0:
            raise ConfigError("filters: значения не могут быть отрицательными")
        return cls(max_weight=max_weight, min_rate_per_mile=min_rpm,
                   hot_rate_per_mile=hot_rpm, quiet=QuietHours.parse(data.get("quiet")),
                   routes=dict(routes or {}))

    def keep(self, load: Load) -> bool:
        route = self.routes.get(load.lane) if load.lane else None
        limit = (route.max_weight if route is not None and route.max_weight
                 else self.max_weight)
        if limit:
            weight = pounds(load.weight)
            if weight is not None and weight > limit:
                return False
        if route is not None:
            # Биржа не умеет искать этот набор типов сама (CH — один тип, Echo и Emerge
            # без веса) — лишнее отсеиваем здесь. Тип не указан — груз не выбрасываем.
            kinds = kinds_of(load.equipment)
            if kinds and not kinds & set(route.trailers):
                return False
        if self.min_rate_per_mile:
            rpm = rate_per_mile(load)
            if rpm is not None and rpm < self.min_rate_per_mile:
                return False
        return True

    def apply(self, loads: Iterable[Load]) -> list[Load]:
        loads = list(loads)
        kept = [load for load in loads if self.keep(load)]
        dropped = len(loads) - len(kept)
        if dropped:
            LOG.debug("Общие правила отсеяли %s груз(ов) (вес до %s, от $%s/mi)",
                     dropped, self.max_weight or "—", self.min_rate_per_mile or "—")
        return kept

    def mark(self, loads: Iterable[Load]) -> list[Load]:
        """Новые копии грузов с пометкой «выгодный» там, где ставка за милю высокая."""
        if not self.hot_rate_per_mile:
            return list(loads)
        return [replace(load, hot=True) if (rate_per_mile(load) or 0) >= self.hot_rate_per_mile
                else load for load in loads]
