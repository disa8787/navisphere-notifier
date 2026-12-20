"""Пауза уведомлений: машина загружена — грузы пока не нужны.

Бот на паузе продолжает читать биржи и запоминать грузы, но в чат их не шлёт.
Поэтому после паузы не прилетает пачка устаревших грузов — только новые.

Пауза хранится в `pause.json` рядом с остальным состоянием: её ставят и
команда в чате, и меню, а читает цикл опроса.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

from .errors import ConfigError

LOG = logging.getLogger(__name__)

MAX_HOURS = 72
DURATION = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(ч|час|часа|часов|h|м|мин|m|min)?$", re.I)
MINUTE_UNITS = {"м", "мин", "m", "min"}
HOW_TO = "Например: /pause 2ч, /pause 30м или просто /pause — до команды /resume."


def parse_hours(text: str) -> float | None:
    """«2ч» → 2, «30м» → 0.5, пусто → None (до /resume)."""
    raw = " ".join(str(text or "").split()).lower()
    if not raw:
        return None
    match = DURATION.match(raw)
    if not match:
        raise ConfigError(f"Не понял, на сколько поставить паузу. {HOW_TO}")
    value = float(match.group(1).replace(",", "."))
    hours = value / 60 if (match.group(2) or "") in MINUTE_UNITS else value
    if hours <= 0 or hours > MAX_HOURS:
        raise ConfigError(f"Пауза бывает от минуты до {MAX_HOURS} часов. {HOW_TO}")
    return hours


def pause(path: Path, *, hours: float | None, now: float | None = None) -> dict:
    """Ставит паузу. hours=None — до /resume."""
    moment = time.time() if now is None else now
    state = {"since": moment, "until": moment + hours * 3600 if hours else 0}
    Path(path).write_text(json.dumps(state), encoding="utf-8")
    return state


def resume(path: Path) -> bool:
    """Снимает паузу. False — её и не было."""
    target = Path(path)
    if not target.exists():
        return False
    target.unlink()
    return True


def is_paused(path: Path, *, now: float | None = None) -> bool:
    state = _read(path)
    if state is None:
        return False
    until = float(state.get("until") or 0)
    return until == 0 or until > (time.time() if now is None else now)


def expired(path: Path, *, now: float | None = None) -> bool:
    """Пауза на время закончилась сама — об этом стоит сказать в чат."""
    state = _read(path)
    if state is None:
        return False
    until = float(state.get("until") or 0)
    return 0 < until <= (time.time() if now is None else now)


def describe(path: Path, *, now: float | None = None) -> str:
    """«⏸ Пауза до 18:30» или пусто, если бот работает."""
    if not is_paused(path, now=now):
        return ""
    until = float((_read(path) or {}).get("until") or 0)
    if not until:
        return "⏸ Уведомления на паузе до команды /resume"
    return f"⏸ Уведомления на паузе до {datetime.fromtimestamp(until):%H:%M}"


def _read(path: Path) -> dict | None:
    target = Path(path)
    if not target.exists():
        return None
    try:
        state = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        LOG.warning("Файл паузы не читается (%s) — считаю, что паузы нет", exc)
        return None
    return state if isinstance(state, dict) else None
