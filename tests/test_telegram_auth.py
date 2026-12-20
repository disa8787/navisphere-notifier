"""Вход в меню по подписи Telegram: меню открывается из любой кнопки, ключ не нужен."""

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from navisphere.telegram_auth import verify_init_data

TOKEN = "123456:ABC-test-token"
NOW = 1_800_000_000


def signed(fields: dict, token: str = TOKEN) -> str:
    """initData так, как его подписывает Telegram."""
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": digest})


def fields(user_id=5550001234, auth_date=NOW - 60):
    return {"auth_date": str(auth_date), "query_id": "AAH",
            "user": json.dumps({"id": user_id, "first_name": "Dan"}, separators=(",", ":"))}


def test_a_genuine_signature_names_the_user():
    user = verify_init_data(signed(fields()), TOKEN, now=NOW)

    assert user["id"] == 5550001234


def test_a_forged_signature_is_refused():
    data = signed(fields()).replace("Dan", "Eve")

    assert verify_init_data(data, TOKEN, now=NOW) is None


def test_a_signature_from_another_bot_is_refused():
    assert verify_init_data(signed(fields(), token="999:other"), TOKEN, now=NOW) is None


def test_an_old_signature_is_refused():
    old = signed(fields(auth_date=NOW - 3 * 86400))

    assert verify_init_data(old, TOKEN, now=NOW) is None


def test_nothing_or_garbage_is_refused():
    assert verify_init_data("", TOKEN, now=NOW) is None
    assert verify_init_data("hash=abc&user=x", TOKEN, now=NOW) is None
    assert verify_init_data(signed(fields()), "", now=NOW) is None
