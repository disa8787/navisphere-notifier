"""Первый запуск на новом компьютере.

Человеку достаточно знать токен своего бота: остальное мастер выясняет сам —
проверяет токен, просит написать боту и по этому сообщению узнаёт номер чата.
Готовый `.env` с разумными настройками кладётся рядом с exe. Существующий `.env`
мастер не трогает никогда.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

LOG = logging.getLogger(__name__)

TOKEN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$|^\d+:[A-Za-z0-9_-]+$")
MAX_TOKEN_TRIES = 5
CHAT_WAIT_SECONDS = 180
API = "https://api.telegram.org"

DEFAULTS = (
    ("BROWSER_MODE", "attach"),
    ("CDP_PORT", "9222"),
    ("CHROME_PROFILE_DIR", "chrome-profile"),
    ("SEARCH_CONFIG_PATH", "search.json"),
    ("SEEN_STORE_PATH", "seen_loads.json"),
    ("POLL_INTERVAL_SECONDS", "50"),
    ("POLL_JITTER_SECONDS", "5"),
    ("NOTIFY_ON_FIRST_RUN", "0"),
    ("SEEN_TTL_DAYS", "7"),
    ("ALERT_COOLDOWN_MINUTES", "60"),
    ("EMPTY_SOURCE_MINUTES", "15"),
    ("LOGIN_WAIT_SECONDS", "300"),
    ("MENU_PORT", "8765"),
    ("MINI_APP_URL", ""),
    ("USE_TUNNEL", "1"),
    ("LOG_LEVEL", "INFO"),
)


class TelegramProbe:
    """Настоящий Telegram: проверить токен и прочитать первые сообщения."""

    def bot_name(self, token: str) -> str:
        try:
            answer = requests.get(f"{API}/bot{token}/getMe", timeout=15).json()
        except (requests.RequestException, ValueError):
            return ""
        return str((answer.get("result") or {}).get("username") or "") if answer.get("ok") else ""

    def chats(self, token: str, offset: int) -> list:
        try:
            answer = requests.post(f"{API}/bot{token}/getUpdates",
                                   json={"offset": offset, "timeout": 20}, timeout=35).json()
        except (requests.RequestException, ValueError):
            return []
        return list(answer.get("result") or []) if answer.get("ok") else []


@dataclass
class FirstRun:
    """Диалог в окне exe: токен → сообщение боту → готовые настройки."""

    ask: Callable[[str], str] = input
    say: Callable[[str], None] = print
    telegram: object = field(default_factory=TelegramProbe)
    wait_seconds: int = CHAT_WAIT_SECONDS
    pause: Callable[[float], None] = time.sleep
    # Проверка токена Cloudflare (для постоянного адреса меню).
    cloudflare: Callable[[str], bool] = field(default=lambda token: cloudflare_works(token))

    def write(self, root: Path) -> Path | None:
        """Создаёт `.env`, если его ещё нет. None — файл уже был или не вышло."""
        target = Path(root) / ".env"
        if target.exists():
            return None
        settings = self.collect()
        if settings is None:
            return None
        target.write_text(env_text(settings), encoding="utf-8")
        self.say(f"      Настройки сохранены: {target}")
        return target

    def collect(self) -> dict | None:
        """Спрашивает токен и узнаёт чат. None — человек не справился или передумал."""
        self.say("      Первый запуск на этом компьютере — настроим Telegram.")
        self.say("      Токен бота выдаёт @BotFather (строка вида 123456:ABC-…).")
        token = self._token()
        if not token:
            self.say("      Без токена бот работать не сможет. Запустите exe заново.")
            return None
        chat = self._chat(token)
        if not chat:
            return None
        settings = {"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat}
        lasting = self._cloudflare()
        if lasting:
            settings["CLOUDFLARE_API_TOKEN"] = lasting
        return settings

    def _cloudflare(self) -> str:
        """Необязательно: токен Cloudflare — у меню будет постоянный адрес."""
        self.say("      Необязательно: постоянный адрес меню (бесплатный аккаунт Cloudflare,")
        self.say("      токен по шаблону «Edit Cloudflare Workers»). Нет токена — просто Enter.")
        token = "".join(str(self.ask("      Токен Cloudflare: ")).split())
        if not token:
            return ""
        if not self.cloudflare(token):
            self.say("      Cloudflare не принял токен — меню будет по временному адресу.")
            self.say("      Токен можно вписать позже в .env: CLOUDFLARE_API_TOKEN=…")
            return ""
        self.say("      Токен Cloudflare подходит — адрес меню будет постоянным.")
        return token

    def _token(self) -> str:
        for _ in range(MAX_TOKEN_TRIES):
            token = "".join(str(self.ask("      Вставьте токен бота и нажмите Enter: ")).split())
            if not TOKEN.match(token):
                self.say("      Это не похоже на токен — попробуйте ещё раз.")
                continue
            name = self.telegram.bot_name(token)
            if not name:
                self.say("      Telegram не принял этот токен — проверьте и вставьте снова.")
                continue
            self.say(f"      Подключился к боту @{name}.")
            return token
        return ""

    def _chat(self, token: str) -> str:
        self.say("      Теперь откройте этого бота в Telegram и отправьте ему /start.")
        deadline = time.monotonic() + self.wait_seconds
        offset = 0
        while True:
            for update in self.telegram.chats(token, offset):
                offset = max(offset, int(update.get("update_id", 0)) + 1)
                chat = ((update.get("message") or {}).get("chat") or {})
                if chat.get("id") is not None:
                    self.say("      Чат найден — сюда будут приходить грузы.")
                    return str(chat["id"])
            if time.monotonic() >= deadline:
                break
            self.pause(1)
        self.say("      Сообщения не дождался. Отправьте боту /start и запустите exe заново.")
        return ""


def env_text(settings: dict) -> str:
    """Содержимое `.env`: секреты из диалога плюс настройки по умолчанию."""
    lines = ["# Настройки бота. Создано мастером первого запуска.",
             f"TELEGRAM_BOT_TOKEN={settings['TELEGRAM_BOT_TOKEN']}",
             f"TELEGRAM_CHAT_ID={settings['TELEGRAM_CHAT_ID']}", "",
             "# Постоянный адрес меню: токен Cloudflare (шаблон «Edit Cloudflare Workers»).",
             f"CLOUDFLARE_API_TOKEN={settings.get('CLOUDFLARE_API_TOKEN', '')}", ""]
    lines.extend(f"{key}={profile_home() if key == 'CHROME_PROFILE_DIR' else value}"
                 for key, value in DEFAULTS)
    return "\n".join(lines) + "\n"


def cloudflare_works(token: str) -> bool:
    """Видит ли токен хоть один аккаунт Cloudflare."""
    try:
        answer = requests.get("https://api.cloudflare.com/client/v4/accounts", timeout=15,
                              headers={"authorization": f"Bearer {token}"}).json()
    except (requests.RequestException, ValueError):
        return False
    return bool(answer.get("success") and answer.get("result"))


def profile_home() -> Path:
    """Постоянная папка профиля Chrome — вне папки с exe.

    Новую версию бота часто распаковывают в новую папку; профиль рядом с exe
    остался бы в старой, и входы на биржи пришлось бы проходить заново.
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "NavisphereBot" / "chrome-profile"
