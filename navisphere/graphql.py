"""Тонкий клиент GraphQL.

Нужен сайтам, которые отдают выдачу не в HTML, а одним запросом: так данные
приходят целиком и со всеми полями, без кликов по строкам и листания.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .errors import FetchError, RateLimited, SessionExpired
from .http_pool import kept_open

LOG = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 45
# Сервер отвечает так, когда токен протух: это не поломка разметки, а разлогин.
UNAUTHORIZED = (401, 403)
TOO_MANY = 429
# Шлюз сайта не справляется: долбить дальше — верный путь к блокировке входа.
# 520–524 — то же от Cloudflare: сервер сайта не ответил ему вовремя.
OVERLOADED = (502, 503, 504, 520, 521, 522, 523, 524)
# Так GraphQL-серверы говорят «вход кончился» с кодом 200: Emerge отвечает
# «Authentication required». Это повод взять свежий вход со вкладки, а не сбой.
AUTH_WORDS = ("authentication required", "unauthenticated", "unauthorized",
              "not authenticated", "jwt expired", "token expired", "invalid token")
AUTH_CODES = {"UNAUTHENTICATED", "UNAUTHORIZED"}


def _default_opener(request, timeout=DEFAULT_TIMEOUT_SECONDS):
    """Соединение с биржей живёт между запросами (`http_pool`): без нового TLS каждый раз."""
    return kept_open(request, timeout=timeout)


@dataclass(frozen=True)
class GraphQL:
    """Запросы к одному GraphQL-адресу с заголовками, снятыми у страницы."""

    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    opener: Callable = _default_opener

    def ask(self, query: str, variables: Mapping[str, Any] | None = None,
            name: str = "") -> dict:
        """Выполняет запрос и возвращает содержимое `data`."""
        payload: dict[str, Any] = {"query": query, "variables": dict(variables or {})}
        if name:
            payload["operationName"] = name

        request = urllib.request.Request(self.url, data=json.dumps(payload).encode("utf-8"),
                                         method="POST")
        request.add_header("content-type", "application/json")
        request.add_header("accept", "application/json")
        for key, value in self.headers.items():
            request.add_header(key, value)

        try:
            with self.opener(request, timeout=self.timeout_seconds) as response:
                answer = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise _from_http_error(exc, name) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise FetchError(f"{name or 'запрос'}: сайт не ответил ({exc})") from exc

        if answer.get("errors"):
            text = f"{name or 'запрос'}: " + _errors_text(answer["errors"])
            if _signed_out(answer["errors"]):
                raise SessionExpired(text + " — беру свежий вход")
            raise FetchError(text)
        return answer.get("data") or {}


def post_json(url: str, headers: Mapping[str, str], body: Any, *, name: str = "",
              timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
              opener: Callable = _default_opener) -> Any:
    """POST с JSON — для сайтов, у которых поиск не GraphQL, а обычный запрос."""
    return _send(url, headers, json.dumps(body).encode("utf-8"), "POST",
                 name=name, timeout_seconds=timeout_seconds, opener=opener)


def get_json(url: str, headers: Mapping[str, str], *, name: str = "",
             timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
             opener: Callable = _default_opener) -> Any:
    """GET с ответом в JSON — например карточка груза."""
    return _send(url, headers, None, "GET", name=name, timeout_seconds=timeout_seconds,
                 opener=opener)


def _send(url: str, headers: Mapping[str, str], data: bytes | None, method: str, *,
          name: str, timeout_seconds: int, opener: Callable) -> Any:
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("accept", "application/json")
    if data is not None:
        request.add_header("content-type", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)
    label = name or urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1] or "запрос"
    try:
        with opener(request, timeout=timeout_seconds) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        raise _from_http_error(exc, label) from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise FetchError(f"{label}: сайт не ответил ({exc})") from exc


def _from_http_error(exc: urllib.error.HTTPError, name: str) -> Exception:
    if exc.code in UNAUTHORIZED:
        return SessionExpired(f"{name or 'запрос'}: сайт не принял вход (HTTP {exc.code})")
    body = ""
    try:
        body = exc.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 — тело прочитать не вышло, обойдёмся кодом
        body = ""
    detail = ""
    try:
        detail = _errors_text(json.loads(body).get("errors") or [])
    except Exception:  # noqa: BLE001 — не JSON, берём как есть
        detail = body[:200]
    if exc.code == TOO_MANY:
        return RateLimited(f"{name or 'запрос'}: сайт просит реже (HTTP 429)")
    if exc.code in OVERLOADED:
        return RateLimited(f"{name or 'запрос'}: сайт перегружен (HTTP {exc.code})",
                           status=exc.code)
    return FetchError(f"{name or 'запрос'}: HTTP {exc.code} {detail}".strip())


def _signed_out(errors: list) -> bool:
    """Ошибки GraphQL говорят, что вход кончился."""
    for item in errors if isinstance(errors, list) else []:
        if not isinstance(item, Mapping):
            continue
        code = str((item.get("extensions") or {}).get("code") or "").upper()
        message = str(item.get("message") or "").lower()
        if code in AUTH_CODES or any(word in message for word in AUTH_WORDS):
            return True
    return False


def _errors_text(errors: list) -> str:
    messages = [str(item.get("message", item))[:200] for item in errors[:3]]
    return "; ".join(messages)
