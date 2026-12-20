"""Тихие часы: ночью только 🔥 или ничего, утром — одна сводка пропущенного.

Грузы в тихие часы бот читает и запоминает как обычно, поэтому утром не прилетает
пачка старья. Вместо этого — одно сообщение: сколько пришло и лучшие по ставке
за милю, со ссылками.
"""

from __future__ import annotations

import html
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .loads import Load, clean
from .rules import QUIET_SILENT, rate_per_mile
from .telegram import escape

LOG = logging.getLogger(__name__)

DIGEST_LIMIT = 500
TOP = 5


def mode_now(rules, now: datetime | None = None) -> str:
    """Режим тихих часов прямо сейчас: «» — обычное время."""
    hours = getattr(rules, "quiet", None)
    if hours is None or not hours.active(now or datetime.now()):
        return ""
    return hours.mode


def hold(loads: Iterable[Load], mode: str) -> tuple[list[Load], list[Load]]:
    """(что прислать сейчас, что отложить до утра)."""
    loads = list(loads)
    if mode == QUIET_SILENT:
        return [], loads
    return [load for load in loads if load.hot], [load for load in loads if not load.hot]


def keep(path: Path, loads: Iterable[Load]) -> None:
    """Запоминает отложенные грузы для утренней сводки."""
    items = _read(path)
    for load in loads:
        items.append({
            "board": clean(load.source_name) or clean(load.source),
            "route": " → ".join(part for part in (_city(load.origin), _city(load.destination))
                                if part),
            "rate": clean(load.rate),
            "rpm": round(rate_per_mile(load) or 0.0, 2),
            "pickup": clean(load.pickup_date),
            "url": clean(load.url),
        })
    _write(path, items[-DIGEST_LIMIT:])


def digest(path: Path, *, clear: bool = True) -> str | None:
    """Утренняя сводка. None — за ночь ничего не откладывалось.

    :param clear: сразу очистить. Без этого сводку чистит `forget` — когда она ушла:
        иначе сбой Telegram в 7 утра терял бы всю ночь.
    """
    items = _read(path)
    if not items:
        return None
    if clear:
        _write(path, [])
    best = sorted(items, key=lambda item: item.get("rpm") or 0, reverse=True)[:TOP]
    lines = [f"🌅 <b>Тихие часы закончились.</b> Пока было тихо, пришло "
             f"{len(items)} груз(ов). Лучшие по ставке за милю:"]
    for item in best:
        rpm = f"${item['rpm']:.2f}/mi" if item.get("rpm") else "ставка не указана"
        title = escape(f"{item.get('route') or 'груз'} · {item.get('board')}")
        url = html.escape(str(item.get("url") or ""), quote=True)
        link = f'<a href="{url}">{title}</a>' if url else title
        details = " · ".join(escape(part) for part in (item.get("rate"), item.get("pickup"))
                             if part)
        lines.append(f"• <b>{rpm}</b> — {link}" + (f" · {details}" if details else ""))
    return "\n".join(lines)


def forget(path: Path) -> None:
    """Сводка ушла — отложенное больше не нужно."""
    _write(path, [])


def _city(place: str) -> str:
    text = clean(place)
    return text.split("(")[0].strip(" ,")


def _read(path: Path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _write(path: Path, items: list) -> None:
    try:
        target = Path(path)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        LOG.warning("Сводка тихих часов не сохранилась: %s", exc)
