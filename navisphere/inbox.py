"""Общая почта бота: единственное место, где читаются сообщения из чата.

Telegram отдаёт сообщения по одному разу: кто первый прочитал — тот и сдвинул
очередь. Поэтому и команды меню, и ожидание кода для входа ходят через один
объект, а не дёргают getUpdates каждый сам по себе.
"""

from __future__ import annotations

import logging

LOG = logging.getLogger(__name__)

CONFLICT_TEXT = (
    "⚠️ Этот бот запущен ещё на другом компьютере с тем же токеном. Команды и коды "
    "для входа доходят то до одной копии, то до другой.\n\n"
    "Оставьте одну копию или дайте этой своего бота: @BotFather → /newbot, затем "
    "удалите файл .env рядом с exe и запустите заново."
)


class Inbox:
    """Читает новые сообщения и помнит, на чём остановился."""

    def __init__(self, notifier, last_update_id: int = 0) -> None:
        self.notifier = notifier
        self.last_update_id = int(last_update_id)
        self._conflict_told = False

    def send(self, text: str, **kwargs) -> None:
        """Отправка идёт туда же: так вызывающему нужен один объект, а не два."""
        self.notifier.send(text, **kwargs)

    def send_document(self, filename: str, content: bytes, **kwargs) -> None:
        sender = getattr(self.notifier, "send_document", None)
        if callable(sender):
            sender(filename, content, **kwargs)

    def edit(self, message_id: int, text: str, **kwargs) -> bool:
        """Меняет отправленное сообщение. False — не умеет или не вышло (пришлём новое)."""
        editor = getattr(self.notifier, "edit", None)
        if not callable(editor):
            return False
        try:
            editor(message_id, text, **kwargs)
        except Exception as exc:  # noqa: BLE001 — старое сообщение не поменять, пошлём новое
            LOG.debug("Сообщение не поменялось: %s", exc)
            return False
        return True

    def edit_buttons(self, message_id: int, reply_markup: dict) -> bool:
        """Меняет кнопки под сообщением. False — не умеет или не вышло."""
        editor = getattr(self.notifier, "edit_buttons", None)
        if not callable(editor):
            return False
        try:
            editor(message_id, reply_markup)
        except Exception as exc:  # noqa: BLE001 — старое сообщение Telegram менять не даёт
            LOG.debug("Кнопки не поменялись: %s", exc)
            return False
        return True

    def answer_callback(self, query_id: str, text: str = "") -> None:
        answer = getattr(self.notifier, "answer_callback", None)
        if not callable(answer):
            return
        try:
            answer(query_id, text)
        except Exception as exc:  # noqa: BLE001 — часики погаснут сами
            LOG.debug("На нажатие кнопки не ответили: %s", exc)

    def updates_since(self, offset: int = 0, timeout_seconds: int = 0) -> list[dict]:
        """Новые сообщения. Аргумент offset принимается ради совместимости."""
        reader = getattr(self.notifier, "updates_since", None)
        if not callable(reader):
            return []
        try:
            updates = reader(self.last_update_id + 1, timeout_seconds=timeout_seconds) or []
        except Exception as exc:  # noqa: BLE001 — сеть моргнула, подождём следующего раза
            if "409" in str(exc):
                self._tell_about_conflict()
            else:
                LOG.debug("Сообщения не прочитались: %s", exc)
            return []

        for update in updates:
            try:
                self.last_update_id = max(self.last_update_id, int(update.get("update_id", 0)))
            except (TypeError, ValueError):
                continue
        return list(updates)

    def _tell_about_conflict(self) -> None:
        """Вторая копия бота с тем же токеном: говорим один раз за запуск."""
        if self._conflict_told:
            return
        self._conflict_told = True
        LOG.warning("Telegram: этот токен читает ещё одна копия бота (HTTP 409)")
        try:
            self.notifier.send(CONFLICT_TEXT)
        except Exception as exc:  # noqa: BLE001 — не дошло, хотя бы в журнале есть
            LOG.debug("Про вторую копию не написали: %s", exc)
