"""Одна строка о состоянии бота для верхней панели окна и значка в трее."""

from __future__ import annotations

import time
from typing import Mapping

from .login_alerts import headline
from .supervisor import NEEDS_SETUP, RUNNING, STARTING, STOPPED, WAITING, EngineState

OK, WARN, BAD = "ok", "warn", "bad"
# Цикл идёт каждые несколько секунд: столько молчания — уже повод насторожиться.
STALE_SECONDS = 120


def describe(engine: EngineState, status: Mapping, *, now: float | None = None) -> dict:
    """{"level": ok/warn/bad, "text": что показать}."""
    if engine.state == STARTING:
        return {"level": WARN, "text": "Движок запускается…"}
    if engine.state == WAITING:
        return {"level": BAD, "text": engine.note or "Движок перезапускается…"}
    if engine.state == NEEDS_SETUP:
        return {"level": BAD, "text": engine.note or "Нужны настройки"}
    if engine.state == STOPPED or engine.state != RUNNING:
        return {"level": BAD, "text": "Движок остановлен"}
    return _running(status, time.time() if now is None else now)


def _running(status: Mapping, moment: float) -> dict:
    at = float(status.get("at") or 0)
    if not at:
        return {"level": WARN, "text": "Первый поиск…"}
    age = max(0, int(moment - at))
    if age > STALE_SECONDS:
        return {"level": BAD, "text": f"Поиск молчит уже {age // 60} мин"}
    need = headline(status)
    if need:
        # Биржа ждёт код или вход: строка красная, нажатие открывает вкладку входа.
        return {"level": BAD, "text": need["text"], "slug": need["slug"]}
    failed = [str(name) for name in status.get("failed") or []]
    if failed:
        return {"level": WARN, "text": "Не читается: " + ", ".join(failed)}
    boards = len(status.get("by_source") or {})
    return {"level": OK, "text": f"Ищу на {boards} биржах · {status.get('total', 0)} грузов"}
