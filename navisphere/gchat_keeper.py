"""Чаты брокеров — всегда наготове, а меню знает, какие чаты открыты.

Открыть вкладку Google Chat — это секунды, поэтому открывать её по нажатию поздно. Как только
человек выбрал брокеру чат, расширение открывает его в фоне и держит готовым; дальше номер
уходит сразу. Что видит расширение (на связи ли оно, какие чаты открыты и готовы ли), пишется
в `gchat_state.json` — его читает меню: оно живёт в другом процессе.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

from .gchat import GChatSettings

LOG = logging.getLogger(__name__)

STATE_NAME = "gchat_state.json"
# Как часто сверяться с настройками: выбрали чат в меню — вкладка готова через секунды.
CHECK_SECONDS = 1.0
# Отметка свежее — бот работает; старше — нет.
FRESH_SECONDS = 60
# Перед нажатием кнопки просим расширение проверить вкладки, но не на каждый груз пачки.
WARM_SECONDS = 5.0
OFFLINE = {"connected": False, "tabs": [], "problem": ""}
# Не на связи, но уже было: ставить расширение заново не нужно — открыть браузер.
NEVER = 0.0


class ChatKeeper:
    """Говорит расширению, какие чаты держать открытыми, и пишет состояние для меню."""

    def __init__(self, relay, settings: Callable[[], GChatSettings], state_path: Path, *,
                 every: float = CHECK_SECONDS) -> None:
        self._relay = relay
        self._settings = settings
        self._path = Path(state_path)
        self._every = every
        self._wanted: tuple[str, ...] = ()
        self._warmed = 0.0
        self._saved = 0.0
        self._seen_at = float(_load(self._path).get("seen_at") or NEVER)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        relay.on_change = self.save

    def start(self) -> "ChatKeeper":
        self.save()
        threading.Thread(target=self._run, name="gchat-keeper", daemon=True).start()
        return self

    def close(self) -> None:
        self._stop.set()
        self._write({**OFFLINE, "at": NEVER, "seen_at": self._seen_at})

    def warm(self) -> None:
        """Груз с кнопкой ушёл в Telegram — сейчас нажмут: пусть вкладка точно будет готова."""
        moment = time.monotonic()
        if not self._wanted or moment - self._warmed < WARM_SECONDS:
            return
        self._warmed = moment
        self._relay.keep_ready(self._wanted)

    def save(self) -> None:
        if self._stop.is_set():
            return
        moment, connected = time.time(), bool(self._relay.connected)
        self._seen_at = moment if connected else self._seen_at
        self._saved = moment
        self._write({"at": moment, "connected": connected, "tabs": list(self._relay.tabs),
                     "problem": str(self._relay.problem or ""), "seen_at": self._seen_at})

    def _run(self) -> None:
        while not self._stop.is_set():
            # Отметка «бот работает» — и когда с расширением ничего не происходит.
            if time.time() - self._saved > FRESH_SECONDS / 3:
                self.save()
            try:
                wanted = self._settings().open_chats()
                if wanted != self._wanted:
                    self._wanted = wanted
                    self._relay.keep_ready(wanted)
            except Exception as exc:  # noqa: BLE001 — настройки правят прямо сейчас
                LOG.debug("G-chat: чаты наготове не обновились: %s", exc)
            self._stop.wait(self._every)

    def _write(self, state: dict) -> None:
        with self._lock:
            try:
                temporary = self._path.with_suffix(".tmp")
                temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                os.replace(temporary, self._path)
            except OSError as exc:
                LOG.debug("G-chat: состояние для меню не записалось: %s", exc)


def _load(path: Path) -> dict:
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def read_state(path: Path, *, now: float | None = None) -> dict:
    """Что видит расширение. Нет файла или бот давно молчит — «не на связи».

    `running` — работает ли бот, `seen_at` — когда расширение было на связи (0 — никогда).
    """
    state = _load(path)
    moment = time.time() if now is None else now
    seen_at = float(state.get("seen_at") or NEVER)
    if moment - float(state.get("at") or 0) > FRESH_SECONDS:
        return {**OFFLINE, "running": False, "seen_at": seen_at}
    tabs = [tab for tab in state.get("tabs") or [] if isinstance(tab, dict)]
    return {"connected": state.get("connected") is True, "tabs": tabs,
            "problem": str(state.get("problem") or ""), "running": True, "seen_at": seen_at}
