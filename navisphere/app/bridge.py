"""Мост между окном и движком: короткие просьбы на этом компьютере.

Движок — отдельный процесс, поэтому просит окно по HTTP: открыть вкладку, перезапустить
браузер. Второй запуск программы тем же путём просит первое окно показаться. Слушаем
только этот компьютер и только с ключом, который окно выдало при запуске.

Сами действия выполняет поток окна: сервер лишь кладёт их в очередь.
"""

from __future__ import annotations

import hmac
import json
import logging
import queue
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..embedded import TOKEN_HEADER

LOG = logging.getLogger(__name__)

# Что можно попросить у окна: адрес запроса → действие в очереди.
ROUTES = {"/tabs/open": "open", "/browser/restart": "restart", "/show": "show",
          "/quit": "quit"}
MAX_BODY_BYTES = 64 * 1024


class Bridge:
    def __init__(self) -> None:
        self.token = secrets.token_urlsafe(24)
        self.actions: queue.SimpleQueue = queue.SimpleQueue()
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        if self._server is None:
            return ""
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> str:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name="app-bridge",
                         daemon=True).start()
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def drain(self) -> list[tuple[str, dict]]:
        """Что накопилось для потока окна."""
        found = []
        while True:
            try:
                found.append(self.actions.get_nowait())
            except queue.Empty:
                return found


def _handler_for(bridge: Bridge):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 — имя задано базовым классом
            # Тело читаем всегда и до ответа: на Windows ответ без дочитанного тела рвёт
            # соединение, и вместо «403» клиент видит обрыв.
            try:
                raw = self._read_body()
            except ValueError as exc:
                self._answer(400, {"ok": False, "error": str(exc)})
                return
            given = str(self.headers.get(TOKEN_HEADER) or "")
            if not hmac.compare_digest(given.encode("utf-8"), bridge.token.encode("utf-8")):
                self._answer(403, {"ok": False, "error": "нет доступа"})
                return
            action = ROUTES.get(self.path)
            if action is None:
                self._answer(404, {"ok": False, "error": "неизвестный запрос"})
                return
            try:
                body = _parsed(raw)
            except ValueError as exc:
                self._answer(400, {"ok": False, "error": str(exc)})
                return
            bridge.actions.put((action, body))
            self._answer(200, {"ok": True})

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("content-length") or 0)
            except ValueError as exc:
                raise ValueError("неверная длина запроса") from exc
            if length > MAX_BODY_BYTES:
                raise ValueError("слишком большой запрос")
            return self.rfile.read(length) if length > 0 else b""

        def _answer(self, status: int, body: dict) -> None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args) -> None:
            LOG.debug("Мост: " + fmt, *args)

    return Handler


def _parsed(raw: bytes) -> dict:
    """Тело просьбы окну: объект JSON; пустое — пустой объект."""
    data = json.loads(raw or b"{}")
    if not isinstance(data, dict):
        raise ValueError("ожидался объект")
    return data
