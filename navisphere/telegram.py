"""Отправка уведомлений через Telegram Bot API."""

from __future__ import annotations

import html
import logging
import os
import threading
import time
from dataclasses import dataclass, field, replace

import requests

from .errors import TelegramError

LOG = logging.getLogger(__name__)

# Telegram разрешает свой сервер Bot API; проверки подставляют сюда локальный.
API_ROOT = os.environ.get("TELEGRAM_API_ROOT") or "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4000  # лимит Telegram 4096, оставляем запас
SEND_TIMEOUT_SECONDS = 20
# Запас сверх ожидания на стороне Telegram при чтении ответов.
LONG_POLL_MARGIN_SECONDS = 15
MAX_ATTEMPTS = 3
SEND_PAUSE_SECONDS = 0.5  # мягкий троттлинг: лимит Telegram ~30 сообщений/с


_LOCAL = threading.local()


def _kept_session() -> requests.Session:
    """Одно соединение с Telegram на поток. 2.12: новое соединение на каждое сообщение —
    0,15–0,3 с, открытое — 0,05 с; уведомления о грузах уходят быстрее."""
    session = getattr(_LOCAL, "session", None)
    if session is None:
        session = _LOCAL.session = requests.Session()
    return session


def escape(value: object) -> str:
    """Экранирование для parse_mode=HTML."""
    return html.escape(str(value if value is not None else ""), quote=False)


@dataclass(frozen=True)
class TelegramNotifier:
    token: str = field(repr=False)
    chat_id: str
    session: requests.Session | None = None

    def _post(self, method: str, payload: dict, *, timeout: float = SEND_TIMEOUT_SECONDS) -> dict:
        url = f"{API_ROOT}/bot{self.token}/{method}"
        sender = self.session or _kept_session()
        last_error: Exception | None = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = sender.post(url, json=payload, timeout=timeout)
            except requests.RequestException as exc:
                last_error = exc
                LOG.warning("Telegram %s: сетевая ошибка (%s/%s): %s",
                            method, attempt, MAX_ATTEMPTS, exc)
                time.sleep(2 * attempt)
                continue

            if response.status_code == 429:
                retry_after = _retry_after(response)
                LOG.warning("Telegram %s: rate limit, ждём %sс", method, retry_after)
                time.sleep(retry_after)
                continue

            if response.status_code >= 500:
                last_error = RuntimeError(f"HTTP {response.status_code}")
                LOG.warning("Telegram %s: HTTP %s (%s/%s)",
                            method, response.status_code, attempt, MAX_ATTEMPTS)
                time.sleep(2 * attempt)
                continue

            if not response.ok:
                # 4xx — почти всегда ошибка конфигурации (токен, chat_id, разметка).
                raise TelegramError(
                    f"Telegram {method} вернул HTTP {response.status_code}: "
                    f"{response.text[:500]}"
                )

            return response.json()

        raise TelegramError(f"Telegram {method}: не удалось отправить: {last_error}")

    def send_document(self, filename: str, content: bytes, *, caption: str = "") -> None:
        """Файл в чат: журнал или отчёт о сбое."""
        url = f"{API_ROOT}/bot{self.token}/sendDocument"
        sender = self.session or _kept_session()
        try:
            response = sender.post(url, data={"chat_id": self.chat_id, "caption": caption[:1000]},
                                   files={"document": (filename, content, "text/plain")},
                                   timeout=60)
        except requests.RequestException as exc:
            raise TelegramError(f"Telegram sendDocument: {exc}") from exc
        if not response.ok:
            raise TelegramError(f"Telegram sendDocument вернул HTTP {response.status_code}")

    def for_chat(self, chat_id: str) -> "TelegramNotifier":
        """Тот же бот, другой чат — для дополнительных чатов с грузами."""
        return replace(self, chat_id=str(chat_id))

    def send(self, text: str, *, disable_preview: bool = True,
             reply_markup: dict | None = None, silent: bool = False) -> None:
        """Отправляет сообщение, при необходимости разбивая на части.

        :param reply_markup: кнопки под сообщением — например та, что открывает
            меню бота. Вешаются на последнюю часть, иначе Telegram покажет их
            посреди текста.
        :param silent: без звука — придёт, но телефон не зазвонит.
        """
        chunks = split_message(text)
        for index, chunk in enumerate(chunks, start=1):
            payload = {
                "chat_id": self.chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": disable_preview,
            }
            if reply_markup and index == len(chunks):
                payload["reply_markup"] = reply_markup
            if silent:
                payload["disable_notification"] = True
            self._post("sendMessage", payload)

    def edit(self, message_id: int, text: str, *, reply_markup: dict | None = None) -> None:
        """Меняет уже отправленное сообщение — так кнопки листают экраны на месте.

        Тот же текст и те же кнопки Telegram отвергает («message is not modified») —
        это не ошибка: на экране и так всё как надо.
        """
        payload = {"chat_id": self.chat_id, "message_id": int(message_id),
                   "text": split_message(text)[0], "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            self._post("editMessageText", payload)
        except TelegramError as exc:
            if "message is not modified" not in str(exc):
                raise

    def edit_buttons(self, message_id: int, reply_markup: dict) -> None:
        """Меняет только кнопки под сообщением — текст остаётся как был."""
        try:
            self._post("editMessageReplyMarkup", {
                "chat_id": self.chat_id, "message_id": int(message_id),
                "reply_markup": reply_markup})
        except TelegramError as exc:
            if "message is not modified" not in str(exc):
                raise

    def set_commands(self, commands: list[tuple[str, str]]) -> bool:
        """Список команд для меню «/» в Telegram: (команда без «/», что делает)."""
        try:
            self._post("setMyCommands", {"commands": [
                {"command": name, "description": about[:256]} for name, about in commands]})
        except TelegramError as exc:
            LOG.debug("Список команд не поставили: %s", exc)
            return False
        return True

    def answer_callback(self, query_id: str, text: str = "") -> None:
        """Отвечает на нажатие кнопки: всплывашка с коротким текстом, часики гаснут."""
        payload = {"callback_query_id": str(query_id)}
        if text:
            payload["text"] = text[:190]
        self._post("answerCallbackQuery", payload)

    def set_menu_button(self, url: str, text: str = "Меню") -> bool:
        """Вешает на кнопку рядом с полем ввода открытие мини-приложения.

        Telegram принимает только https-адрес: на локальный он кнопку не поставит,
        и тогда остаётся ссылка в сообщении.
        """
        if not str(url or "").lower().startswith("https://"):
            LOG.debug("Кнопка меню не поставлена: нужен https-адрес")
            return False
        try:
            self._post("setChatMenuButton", {
                "chat_id": self.chat_id,
                "menu_button": {"type": "web_app", "text": text[:16],
                                "web_app": {"url": url}},
            })
        except TelegramError as exc:
            LOG.warning("Кнопку меню поставить не вышло: %s", exc)
            return False
        LOG.info("Кнопка меню в Telegram настроена")
        return True

    def drop_menu_button(self) -> bool:
        """Убирает кнопку меню: пока адреса нет, вести ей некуда."""
        try:
            self._post("setChatMenuButton", {"chat_id": self.chat_id,
                                             "menu_button": {"type": "commands"}})
        except TelegramError as exc:
            LOG.debug("Кнопку меню не убрали: %s", exc)
            return False
        return True

    def updates_since(self, offset: int, *, timeout_seconds: int = 0) -> list[dict]:
        """Новые сообщения боту, начиная с `offset`.

        Нужен, чтобы человек мог ответить боту прямо в чат — например прислать
        одноразовый код для входа.
        """
        # Telegram держит запрос открытым до `timeout` секунд, пока не придёт
        # сообщение. Сетевой таймаут обязан быть дольше — иначе соединение
        # рвётся раньше ответа и сообщение с кодом не доходит никогда.
        wait = int(timeout_seconds)
        payload = self._post("getUpdates", {
            "offset": int(offset),
            "timeout": wait,
            "allowed_updates": ["message", "channel_post", "callback_query"],
        }, timeout=max(SEND_TIMEOUT_SECONDS, wait + LONG_POLL_MARGIN_SECONDS))
        return list(payload.get("result") or [])

    def discover_chats(self) -> list[dict[str, str]]:
        """Чаты из последних апдейтов — чтобы не искать chat_id вручную.

        Работает, пока бот не подключён к webhook и апдейты ещё не забраны.
        """
        payload = self._post("getUpdates", {"limit": 50, "timeout": 0})
        chats: dict[str, dict[str, str]] = {}
        for update in payload.get("result", []):
            for key in ("message", "edited_message", "channel_post", "my_chat_member"):
                chat = (update.get(key) or {}).get("chat")
                if not chat:
                    continue
                chat_id = str(chat.get("id"))
                chats[chat_id] = {
                    "chat_id": chat_id,
                    "type": str(chat.get("type") or ""),
                    "title": str(chat.get("title") or chat.get("username")
                                 or chat.get("first_name") or ""),
                }
        return list(chats.values())


def _retry_after(response: requests.Response) -> int:
    try:
        return max(1, int(response.json().get("parameters", {}).get("retry_after", 5)))
    except (ValueError, AttributeError, requests.JSONDecodeError):
        return 5


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Режет длинный текст по строкам, не разрывая теги посреди строки."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.split("\n"):
        line_size = len(line) + 1
        if size + line_size > limit and current:
            chunks.append("\n".join(current))
            current, size = [], 0
        if line_size > limit:
            # Одна строка длиннее лимита — режем жёстко.
            for start in range(0, len(line), limit):
                chunks.append(line[start:start + limit])
            continue
        current.append(line)
        size += line_size
    if current:
        chunks.append("\n".join(current))
    return chunks
