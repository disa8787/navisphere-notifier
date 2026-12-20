"""Вопрос в Telegram и ожидание ответа.

Нужно для входа: когда сайт просит одноразовый код, бот пишет об этом в чат, а
человек присылает код сообщением. Код по-прежнему добывает и решает отправить
сам пользователь — бот только переносит его в поле на странице. Капчу бот не
решает и не обходит: про неё он просто просит зайти в браузер.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

from .errors import TelegramError

LOG = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 600
DEFAULT_PAUSE_SECONDS = 3
# Длинное ожидание на стороне Telegram: ответ прилетает почти мгновенно.
LONG_POLL_SECONDS = 25
CODE_PATTERN = re.compile(r"\b(\d[\d\s-]{3,10}\d)\b")
# «/code 123456», «код: 123456» — приставки, которые люди пишут по привычке.
PREFIXES = re.compile(r"^\s*(/\w+|код|code|otp|pin)\s*[:\-]?\s*", re.I)


def looks_like_code(text: str) -> bool:
    """Похоже ли сообщение на одноразовый код."""
    return bool(extract_code(text))


def extract_code(text: str) -> str:
    """Достаёт из сообщения сам код: «код 44 55 66» → «445566»."""
    match = CODE_PATTERN.search(str(text or ""))
    if not match:
        return ""
    digits = re.sub(r"\D", "", match.group(1))
    return digits if 4 <= len(digits) <= 10 else ""


@dataclass
class TelegramQuestion:
    """Задаёт вопрос в чат и ждёт ответ от того же чата."""

    notifier: object
    chat_id: str
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    pause_seconds: int = DEFAULT_PAUSE_SECONDS
    last_update_id: int = 0
    asked_at: float = field(default=0.0, repr=False)

    def tell(self, text: str) -> None:
        """Просто сообщает — без ожидания ответа: держать цикл тут незачем."""
        self._send(text)

    def ask(self, text: str) -> str | None:
        """Пишет вопрос и ждёт ответ. Молчание — это None, а не ошибка."""
        self._send(text)
        if not callable(getattr(self.notifier, "updates_since", None)):
            # Читать ответы нечем: сообщение ушло, а ждать его смысла нет.
            LOG.debug("Ответы из Telegram читать нечем — только сообщили")
            return None
        deadline = time.monotonic() + self.timeout_seconds

        while time.monotonic() < deadline:
            for update in self._updates():
                answer = self._answer_from(update)
                if answer:
                    return answer
            if self.pause_seconds:
                time.sleep(self.pause_seconds)
        LOG.warning("Ответа в Telegram не дождались за %s с", self.timeout_seconds)
        return None

    def _send(self, text: str) -> None:
        try:
            self.notifier.send(text)
        except Exception as exc:  # noqa: BLE001 — спросить не вышло, но падать незачем
            LOG.error("Вопрос в Telegram не ушёл: %s", exc)

    def _updates(self) -> list:
        try:
            return self.notifier.updates_since(self.last_update_id + 1,
                                               timeout_seconds=LONG_POLL_SECONDS) or []
        except (TelegramError, Exception) as exc:  # noqa: BLE001 — сеть моргнула
            LOG.warning("Не удалось прочитать ответы: %s", exc)
            return []

    def _answer_from(self, update) -> str:
        """Текст ответа из нужного чата; чужие сообщения пропускаем."""
        try:
            self.last_update_id = max(self.last_update_id, int(update.get("update_id", 0)))
            message = update.get("message") or update.get("channel_post") or {}
            chat = str((message.get("chat") or {}).get("id", ""))
            if chat != str(self.chat_id):
                return ""
            text = str(message.get("text") or "").strip()
            return PREFIXES.sub("", text).strip()
        except Exception as exc:  # noqa: BLE001 — неожиданный формат обновления
            LOG.debug("Обновление не разобралось: %s", exc)
            return ""
