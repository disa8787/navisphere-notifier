"""История встроенного браузера: куда ходили, с поиском и очисткой.

Движок раз в 20 минут перезагружает вкладки бирж ради нового токена — в историю такие
перезагрузки не идут: записываем, только когда адрес вкладки действительно сменился.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

LOG = logging.getLogger(__name__)

KEEP_LINES = 5_000
TRIM_ABOVE_BYTES = 3_000_000
SKIP_PREFIXES = ("about:", "data:", "edge:", "chrome:", "devtools:")


class History:
    def __init__(self, path: Path, *, clock=time.time) -> None:
        self.path = Path(path)
        self._clock = clock
        self._last: dict[str, str] = {}

    def visit(self, tab_id: str, url: str, title: str = "") -> bool:
        """Запоминает переход. False — записывать нечего (тот же адрес, служебная страница)."""
        address = str(url or "").strip()
        if not address or address.startswith(SKIP_PREFIXES):
            return False
        if self._last.get(tab_id) == address:
            return False
        self._last[tab_id] = address
        self._append({"at": self._clock(), "url": address, "title": str(title or "")})
        return True

    def named(self, tab_id: str, url: str, title: str) -> None:
        """Заголовок страницы приходит после перехода — дописываем его к свежей записи."""
        if not title or self._last.get(tab_id) != url:
            return
        entries = self._lines()
        if not entries:
            return
        try:
            last = json.loads(entries[-1])
        except ValueError:
            return
        if last.get("url") == url and not last.get("title"):
            entries[-1] = json.dumps({**last, "title": title}, ensure_ascii=False)
            self._rewrite(entries)

    def search(self, query: str = "", *, limit: int = 200) -> list[dict]:
        """Записи, свежие сверху."""
        needle = str(query or "").strip().lower()
        found: list[dict] = []
        for line in reversed(self._lines()):
            try:
                item = json.loads(line)
            except ValueError:
                continue
            text = f"{item.get('url', '')} {item.get('title', '')}".lower()
            if needle and needle not in text:
                continue
            found.append(item)
            if len(found) >= limit:
                break
        return found

    def clear(self) -> None:
        self._last.clear()
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("История не очистилась: %s", exc)

    def _lines(self) -> list[str]:
        try:
            return self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

    def _append(self, entry: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if self.path.stat().st_size > TRIM_ABOVE_BYTES:
                self._rewrite(self._lines()[-KEEP_LINES:])
        except OSError as exc:
            LOG.debug("История не записалась: %s", exc)

    def _rewrite(self, lines: list[str]) -> None:
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            LOG.debug("История не переписалась: %s", exc)
