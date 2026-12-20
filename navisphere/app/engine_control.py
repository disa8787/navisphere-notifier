"""Кнопки «Бот» в меню программы: движок — это процесс под присмотром окна.

В окне настроек («Navisphere Настройки») бот — отдельный фоновый процесс, и меню
запускает и останавливает его через `bot_control`. В программе со встроенным
браузером движок держит `Supervisor`: «Перезапустить» перезапускает его, а
остановить движок, не закрыв программу, нельзя — иначе программа открыта, а грузы
молча не ищутся.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from ..errors import ConfigError
from .supervisor import NEEDS_SETUP, RUNNING, STARTING, Supervisor

STOP_REFUSED = ("Движок программы работает, пока открыта программа. Чтобы остановить "
                "поиск, закройте программу или поставьте уведомления на паузу.")


class EngineControl:
    """Те же вызовы, что у `bot_control`: status/start/stop/restart(root)."""

    def __init__(self, supervisor: Supervisor) -> None:
        self.supervisor = supervisor

    def status(self, _root: Path, status_path: Path) -> dict:
        try:
            snapshot = json.loads(Path(status_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            snapshot = {}
        state = self.supervisor.state
        running = state.state in (RUNNING, STARTING)
        reason = "" if running else (state.note or "движок не запущен")
        return {"running": running, "last_cycle": snapshot.get("at"),
                "failed": list(snapshot.get("failed") or []), "now": time.time(),
                "reason": reason, "app": True, "setup": state.state == NEEDS_SETUP}

    def start(self, _root: Path) -> None:
        self.supervisor.restart()

    def restart(self, _root: Path) -> None:
        self.supervisor.restart()

    def stop(self, _root: Path) -> None:
        raise ConfigError(STOP_REFUSED)
