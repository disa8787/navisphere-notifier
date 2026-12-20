"""Проверка, что мини-приложение открыл именно владелец бота.

Внутри Telegram страница получает `initData` — данные о том, кто её открыл,
подписанные Telegram ключом, выведенным из токена бота. Подделать подпись без
токена нельзя, поэтому ключ в адресе меню становится не нужен: меню открывается
из любой кнопки, старой или новой. Схема — из документации Telegram:
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

# Подпись свежая, если меню открыто не раньше суток назад.
MAX_AGE_SECONDS = 24 * 60 * 60


def verify_init_data(init_data: str, bot_token: str, *, now: float | None = None,
                     max_age_seconds: int = MAX_AGE_SECONDS) -> dict | None:
    """Пользователь из подписанных данных Telegram. None — подпись не та или устарела."""
    if not init_data or not bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        opened = int(pairs.get("auth_date") or 0)
        user = json.loads(pairs.get("user") or "{}")
    except (TypeError, ValueError):
        return None
    moment = time.time() if now is None else now
    if not opened or moment - opened > max_age_seconds:
        return None
    return user if isinstance(user, dict) and user.get("id") is not None else None
