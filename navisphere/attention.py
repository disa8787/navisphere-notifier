"""Что на входе в биржу ждёт человека: код, капча или вход руками.

30.11 человек попросил: если сайт просит код — пусть всплывает сообщение, что код нужно ввести.
Движок отмечает такую биржу (`need`), окно показывает уведомление Windows и красную строку,
а нажатие открывает вкладку биржи. Биржа снова прочиталась — отметка снимается (`clear`).
В status.json уходит `snapshot()`.

Код по-прежнему добывает и вводит (или присылает в Telegram) сам человек.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

CODE, CAPTCHA, LOGIN = "code", "captcha", "login"
KINDS = (CODE, CAPTCHA, LOGIN)


@dataclass(frozen=True)
class Need:
    slug: str
    board: str
    kind: str
    since: float
    # Сайт страницы входа (без адреса целиком): по нему окно находит нужную вкладку.
    host: str = ""


class Attention:
    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or (lambda: time.time())
        self._lock = threading.Lock()
        self._items: dict[str, Need] = {}

    def need(self, slug: str, board: str, kind: str, *, url: str = "") -> None:
        """Биржа ждёт человека. Та же просьба повторно — время прежнее (окно не мигает)."""
        if kind not in KINDS or not slug:
            return
        host = (urlsplit(url).hostname or "") if url else ""
        with self._lock:
            known = self._items.get(slug)
            since = known.since if known is not None and known.kind == kind else self._clock()
            self._items[slug] = Need(slug=slug, board=board or slug, kind=kind, since=since,
                                     host=host or (known.host if known else ""))

    def clear(self, slug: str) -> None:
        with self._lock:
            self._items.pop(slug, None)

    def snapshot(self) -> list[dict]:
        with self._lock:
            items = sorted(self._items.values(), key=lambda item: item.since)
        return [{"slug": item.slug, "board": item.board, "kind": item.kind,
                 "since": item.since, "host": item.host} for item in items]


ATTENTION = Attention()
