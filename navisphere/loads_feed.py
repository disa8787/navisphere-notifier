"""Лента показанных грузов: то, что ушло в Telegram, — для окна программы.

Один груз — одна строка JSON в конце файла: дописать дёшево, а прочитать последние
можно и пока бот работает. Файл не растёт бесконечно: длинный обрезается до свежих.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from .loads import Load, clean
from .rules import rate_per_mile

LOG = logging.getLogger(__name__)

FEED_NAME = "recent_loads.jsonl"
KEEP_LINES = 2_000
TRIM_ABOVE_BYTES = 2_000_000


def entry_of(load: Load, note: str = "", *, why: str = "new",
             now: float | None = None) -> dict:
    """Что показать о грузе в ленте."""
    return {
        "at": time.time() if now is None else now,
        "board": clean(load.source_name) or clean(load.source),
        "slug": clean(load.source),
        "load_id": clean(load.load_id),
        "origin": clean(load.origin),
        "destination": clean(load.destination),
        "pickup": clean(load.pickup_date),
        "delivery": clean(load.delivery_date),
        "rate": clean(load.rate),
        "rpm": round(rate_per_mile(load) or 0.0, 2),
        "miles": clean(load.miles),
        "weight": clean(load.weight),
        "equipment": clean(load.equipment),
        "booking": clean(load.booking) or clean(load.tag),
        "hot": bool(load.hot),
        "lane": clean(load.lane),
        "note": clean(note),
        "why": why,
        "url": clean(load.url),
    }


def add(path: Path, entry: dict) -> None:
    """Дописывает груз в ленту. Сбой записи не должен мешать уведомлениям."""
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if target.stat().st_size > TRIM_ABOVE_BYTES:
            _trim(target)
    except OSError as exc:
        LOG.debug("Лента грузов не записалась: %s", exc)


def read(path: Path, *, limit: int = 200) -> list[dict]:
    """Последние грузы, свежие сверху. Оборванные строки пропускаются."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: list[dict] = []
    for line in reversed(lines):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
        if len(entries) >= limit:
            break
    return entries


def of_lane(path: Path, lane: str, *, limit: int = 200) -> list[dict]:
    """Последние грузы одного маршрута — по всей ленте, а не по последним `limit`."""
    name = str(lane or "").strip()
    return [entry for entry in read(path, limit=KEEP_LINES)
            if str(entry.get("lane") or "") == name][:limit]


def lane_counts(entries: list[dict], *, since: float) -> dict[str, dict]:
    """Сколько грузов прислано по каждому маршруту: всего в ленте, с `since` и когда последний."""
    counts: dict[str, dict] = {}
    for entry in entries:
        name = str(entry.get("lane") or "")
        if not name:
            continue
        at = float(entry.get("at") or 0)
        item = counts.setdefault(name, {"total": 0, "today": 0, "last": 0.0})
        item["total"] += 1
        item["today"] += at >= since
        item["last"] = max(item["last"], at)
    return counts


def _trim(target: Path) -> None:
    lines = target.read_text(encoding="utf-8").splitlines()[-KEEP_LINES:]
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, target)
