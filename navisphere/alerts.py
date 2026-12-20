"""Служебные сигналы в Telegram с антиспам-кулдауном."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .telegram import TelegramNotifier, escape

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class AlertThrottle:
    """Помнит, когда сигнал такого вида уходил в последний раз."""

    path: Path
    cooldown_minutes: int

    def _read(self) -> dict[str, float]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float))}
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            LOG.warning("Не прочитать %s (%s), считаем кулдаун пустым", self.path, exc)
            return {}

    def _write(self, state: dict[str, float]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def should_send(self, kind: str, *, now: float | None = None) -> bool:
        last = self._read().get(kind)
        if last is None:  # такой сигнал ещё ни разу не уходил
            return True
        moment = time.time() if now is None else now
        return moment - last >= self.cooldown_minutes * 60

    def mark_sent(self, kind: str, *, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        state = self._read()
        state[kind] = moment
        self._write(state)

    def clear(self, kind: str) -> None:
        state = self._read()
        if state.pop(kind, None) is not None:
            self._write(state)


def send_alert(
    notifier: TelegramNotifier,
    throttle: AlertThrottle,
    kind: str,
    title: str,
    detail: str,
) -> bool:
    """Отправляет служебный сигнал, если кулдаун позволяет. True — отправлено."""
    if not throttle.should_send(kind):
        LOG.info("Сигнал %r подавлен кулдауном", kind)
        return False
    try:
        notifier.send(f"⚠️ <b>{escape(title)}</b>\n{escape(detail)}")
    except Exception as exc:  # noqa: BLE001 — падение Telegram не должно скрыть исходную ошибку
        LOG.error("Не удалось отправить сигнал в Telegram: %s", exc)
        return False
    throttle.mark_sent(kind)
    return True
