"""Маленький сервер меню: отдаёт страницу и обслуживает её запросы.

Живёт в фоновом потоке рядом с опросом и слушает только этот компьютер. Ничего
тяжёлого: ни фреймворков, ни зависимостей — иначе сборка в один exe усложняется
ради пары страниц.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .panel_ui import PAGE as PANEL_PAGE
from .webapi import Api
from .webui import PAGE

LOG = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def new_key() -> str:
    """Новый ключ доступа к меню."""
    return secrets.token_urlsafe(16)


def stored_key(path: Path) -> str:
    """Ключ меню, который не меняется от запуска к запуску.

    Раньше ключ был новым при каждом старте бота, и меню, открытое из старой кнопки
    или сообщения, отвечало «Неверный ключ». Ключ хранится только на этом компьютере.
    """
    target = Path(path)
    try:
        known = target.read_text(encoding="utf-8").strip()
    except OSError:
        known = ""
    if len(known) >= 16:
        return known
    key = new_key()
    try:
        target.write_text(key, encoding="utf-8")
    except OSError as exc:
        LOG.warning("Ключ меню не сохранился (%s) — после перезапуска будет новый", exc)
    return key


class MenuServer:
    """Сервер меню, который можно поднять и остановить."""

    def __init__(self, api: Api, *, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
        self.api = api
        self.host = host
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        if self._server is None:
            return f"http://{self.host}:{self.port}"
        return f"http://{self.host}:{self._server.server_address[1]}"

    @property
    def menu_url(self) -> str:
        """Ссылка, по которой открывается меню."""
        return f"{self.base_url}/?key={self.api.key}"

    def start(self) -> None:
        if self._server is not None:
            return
        handler = _make_handler(self.api)
        self._server = ThreadingHTTPServer((self.host, self.port), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="navisphere-menu", daemon=True)
        self._thread.start()
        LOG.info("Меню бота: %s", self.menu_url)

    def stop(self) -> None:
        if self._server is None:
            return
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception as exc:  # noqa: BLE001 — остановка не обязана быть гладкой
            LOG.debug("Сервер меню остановился с шумом: %s", exc)
        finally:
            self._server = None
            self._thread = None


def _make_handler(api: Api):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802 — имя задано базовым классом
            parts = urlsplit(self.path)
            key = (parse_qs(parts.query).get("key") or [""])[0]
            if parts.path.rstrip("/") in ("", "/"):
                self._send_page(PAGE)
                return
            if parts.path.rstrip("/") == "/panel":
                self._send_page(PANEL_PAGE)
                return
            answer = api.handle("GET", parts.path, key=key, init_data=self._init_data())
            self._send_json(answer.status, answer.body)

        def do_POST(self) -> None:  # noqa: N802 — имя задано базовым классом
            parts = urlsplit(self.path)
            key = (parse_qs(parts.query).get("key") or [""])[0]
            try:
                body = self._read_json()
            except ValueError:
                self._send_json(400, {"error": "тело запроса не разобралось"})
                return
            answer = api.handle("POST", parts.path, key=key, body=body,
                                init_data=self._init_data())
            self._send_json(answer.status, answer.body)

        # ------------------------------------------------------------ детали

        def _init_data(self) -> str:
            """Подписанные Telegram данные о том, кто открыл мини-приложение."""
            return str(self.headers.get("X-Telegram-Init-Data") or "")

        def _read_json(self) -> dict:
            length = int(self.headers.get("content-length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw or b"{}")
            except json.JSONDecodeError as exc:
                raise ValueError(str(exc)) from exc
            return data if isinstance(data, dict) else {}

        def _send_page(self, page: str) -> None:
            payload = page.encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8")
            # Страница меняется вместе с ботом — старую из кэша показывать нельзя.
            self.send_header("cache-control", "no-store")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, status: int, body) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args) -> None:
            # По умолчанию сервер пишет каждую строку в stderr и засоряет окно.
            LOG.debug("Меню: " + fmt, *args)

    return Handler
