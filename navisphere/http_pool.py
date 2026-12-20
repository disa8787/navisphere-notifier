"""Запросы к биржам по открытым соединениям.

Раньше каждый запрос открывал новое соединение: TCP и TLS заново. Замер 10.12: до сервера
Echo ~130 мс туда-обратно, и новое соединение стоило ~260 мс на каждый запрос (поиск и
цена — вдвое больше); CH и Emerge за Cloudflare — ~30 мс. Теперь соединение с биржей
живёт между чтениями, а ответ приходит сжатым.

Снаружи всё как у `urllib.request.urlopen`: ответ с `.read()`, ошибки — `HTTPError` и
`URLError`. Куки сайта не копим, как и раньше: запрос несёт только заголовки входа.
Если в системе задан прокси, идём старым путём через urllib — он прокси понимает.
"""

from __future__ import annotations

import io
import sys
import urllib.error
import urllib.parse
import urllib.request

import urllib3
from urllib3.exceptions import MaxRetryError, ProtocolError
from urllib3.util import Retry, Timeout

# Соединений на одну биржу: 4 направления, у каждого до 6 карточек сразу.
CONNECTIONS_PER_HOST = 32
HOSTS = 16
CONNECT_TIMEOUT_SECONDS = 10.0
# Без своего заголовка запрос представляется так же, как раньше через urllib.
USER_AGENT = "Python-urllib/%d.%d" % sys.version_info[:2]
# Разжать умеем только это — так и просим, что бы ни пришло в заголовках страницы.
ACCEPT_ENCODING = "gzip, deflate"
# Сервер закрыл простаивавшее соединение в тот миг, когда по нему пошёл запрос, —
# повторяем раз по новому. Все запросы к биржам — чтение, повтор ничего не меняет.
DROPPED_RETRIES = 1

# Сам пул не повторяет ничего: долгий ответ — не повод ждать вдвое дольше, а 429 и 5xx
# уходят наверх как есть, и биржа отдыхает, как раньше.
_NO_RETRY = Retry(total=None, connect=0, read=0, redirect=5, status=0, other=0,
                  raise_on_status=False, raise_on_redirect=False)
_POOL = urllib3.PoolManager(num_pools=HOSTS, maxsize=CONNECTIONS_PER_HOST, block=False,
                            retries=_NO_RETRY)


class _Answer:
    """Прочитанный ответ — как у urlopen: `.read()` и `with`."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> "_Answer":
        return self

    def __exit__(self, *_exc) -> bool:
        return False


def kept_open(request: urllib.request.Request, timeout: float = 45.0):
    """Запрос по открытому соединению; ответ и ошибки — как у `urllib.request.urlopen`."""
    if _behind_proxy(request.full_url):
        return urllib.request.urlopen(request, timeout=timeout)
    limits = Timeout(connect=min(float(timeout), CONNECT_TIMEOUT_SECONDS), read=float(timeout))
    response = _ask(request, _headers_of(request), limits)
    if response.status >= 400:
        raise urllib.error.HTTPError(request.full_url, response.status, response.reason or "",
                                     response.headers, io.BytesIO(response.data))
    return _Answer(response.data)


def _ask(request: urllib.request.Request, headers: dict, limits: Timeout):
    """Один запрос; оборванное сервером соединение — ещё раз по новому."""
    for attempt in range(DROPPED_RETRIES + 1):
        try:
            return _POOL.request(request.get_method(), request.full_url, body=request.data,
                                 headers=headers, timeout=limits)
        except urllib3.exceptions.HTTPError as exc:
            reason = exc.reason if isinstance(exc, MaxRetryError) else exc
            if attempt >= DROPPED_RETRIES or not isinstance(reason, ProtocolError):
                raise urllib.error.URLError(reason) from exc
    raise AssertionError("unreachable")


def _headers_of(request: urllib.request.Request) -> dict:
    """Заголовки запроса плюс то, что раньше добавлял urllib сам."""
    headers = {name: value for name, value in request.header_items()
               if name.lower() != "accept-encoding"}
    if not any(name.lower() == "user-agent" for name in headers):
        headers["User-Agent"] = USER_AGENT
    headers["Accept-Encoding"] = ACCEPT_ENCODING
    return headers


def _behind_proxy(url: str) -> bool:
    """В системе прокси для этого адреса — пул его не знает, нужен urllib."""
    parts = urllib.parse.urlsplit(url)
    proxies = urllib.request.getproxies()
    if not (proxies.get(parts.scheme) or proxies.get("all")):
        return False
    return not urllib.request.proxy_bypass(parts.hostname or "")
