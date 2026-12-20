"""Уведомления о грузах на компьютере — от значка программы у часов.

Движок пишет каждый присланный груз в ленту (`recent_loads.jsonl`); грузам для компьютера
ставит отметку `desktop` (Настройки → Уведомления → «На этом компьютере»). Окно раз в
секунду дочитывает новые строки (`FeedTail`) и показывает уведомление Windows (`alert_of`):
один груз — маршрут и ставка, несколько сразу — одно общее. Нажатие открывает груз во
вкладке программы. Сети не нужно: всё на этом компьютере.

Звук и показ уведомлений — по правилам Windows (Параметры → Уведомления), их не трогаем.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .tabs_model import SHORT_NAMES

# Пределы Windows для всплывающего уведомления значка.
TITLE_LIMIT = 63
TEXT_LIMIT = 255
LIST_LIMIT = 3
MARKS = {"again": "♻️ ", "changed": "🔄 "}
DEADHEAD = re.compile(r"\s*\(\s*[\d,]+\s*mi\s*\)", re.I)


@dataclass(frozen=True)
class Alert:
    title: str
    text: str
    url: str


class FeedTail:
    """Новые строки ленты с прошлого раза. Что было до запуска окна — не всплывает."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.offset: int | None = None

    def new_entries(self) -> list[dict]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if self.offset is None or size < self.offset:
            # Первый взгляд или лента обрезана: старое не показываем, ждём новое.
            self.offset = size
            return []
        if size == self.offset:
            return []
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read(size - self.offset)
        except OSError:
            return []
        end = chunk.rfind(b"\n")
        if end < 0:
            return []                   # строку ещё дописывают
        self.offset += end + 1
        entries = []
        for line in chunk[:end].splitlines():
            try:
                item = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(item, dict):
                entries.append(item)
        return entries


def alert_of(entries: Iterable[Mapping]) -> Alert | None:
    """Одно уведомление на всё новое для компьютера; нечего показать — None."""
    wanted = [item for item in entries if item.get("desktop")]
    if not wanted:
        return None
    if len(wanted) == 1:
        item = wanted[0]
        title = (MARKS.get(str(item.get("why")), "") + ("🔥 " if item.get("hot") else "")
                 + _board(item) + " · " + _route(item))
        return Alert(_cut(title, TITLE_LIMIT), _cut(_facts(item), TEXT_LIMIT),
                     str(item.get("url") or ""))
    lines = [("🔥 " if item.get("hot") else "") + _board(item) + " · " + _route(item)
             + (" · " + str(item["rate"]) if item.get("rate") else "")
             for item in wanted[:LIST_LIMIT]]
    if len(wanted) > LIST_LIMIT:
        lines.append(f"…и ещё {len(wanted) - LIST_LIMIT}")
    first = next((item for item in wanted if item.get("hot")), wanted[0])
    return Alert(_cut(f"{len(wanted)} {_loads_word(len(wanted))}", TITLE_LIMIT),
                 _cut("\n".join(lines), TEXT_LIMIT), str(first.get("url") or ""))


def _board(item: Mapping) -> str:
    name = str(item.get("board") or "")
    return SHORT_NAMES.get(name, name)


def _route(item: Mapping) -> str:
    ends = [DEADHEAD.sub("", str(item.get(end) or "")).strip() for end in ("origin", "destination")]
    return " → ".join(end for end in ends if end)


def _facts(item: Mapping) -> str:
    rpm = item.get("rpm")
    facts = [str(item.get("rate") or ""), f"${float(rpm):.2f}/mi" if rpm else "",
             f"{item['miles']} mi" if item.get("miles") else "", str(item.get("pickup") or ""),
             str(item.get("equipment") or "")]
    return " · ".join(fact for fact in facts if fact)


def _loads_word(count: int) -> str:
    """2 новых груза, 5 новых грузов, 21 новый груз."""
    if count % 10 == 1 and count % 100 != 11:
        return "новый груз"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "новых груза"
    return "новых грузов"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"
