"""Лента показанных грузов: то, что ушло в Telegram, — для окна программы.

Один груз — одна строка JSON в конце файла: дописать дёшево, а прочитать последние
можно и пока бот работает. Файл не растёт бесконечно: длинный обрезается до свежих.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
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
        "commodity": clean(load.commodity),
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
    if limit <= 0:
        return []
    try:
        return _read(Path(path), limit)
    except OSError:
        return []


def _read(path: Path, limit: int) -> list[dict]:
    # Делим только по LF. Повреждённый UTF-8 в конце не скрывает всю историю.
    entries = []
    for line in reversed(path.read_bytes().split(b"\n")):
        if not line:
            continue
        try:
            item = json.loads(line.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
            if len(entries) == limit:
                break
    return entries


class Snapshot:
    """Один снимок на сервер меню для ленты, счётчиков и статистики."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._key = None
        self._entries: list[dict] = []

    def get(self, path: Path) -> list[dict]:
        """Внутренние данные только для чтения. При ошибке повторим на следующем запросе."""
        with self._lock:
            try:
                info = path.stat()
                key = (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                       info.st_ctime_ns)
                if key != self._key:
                    self._entries = _read(path, self._limit)
                    self._key = key
                return self._entries
            except OSError:
                self._key = None
                self._entries = []
                return []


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
        try:
            at = float(entry.get("at") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(at):
            continue
        item = counts.setdefault(name, {"total": 0, "today": 0, "last": 0.0})
        item["total"] += 1
        item["today"] += at >= since
        item["last"] = max(item["last"], at)
    return counts


def _trim(target: Path) -> None:
    lines = target.read_bytes().splitlines()[-KEEP_LINES:]
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_bytes(b"\n".join(lines) + b"\n")
    os.replace(temporary, target)
