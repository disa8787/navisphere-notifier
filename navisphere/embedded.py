"""Бот внутри программы: браузером управляет окно, а движок только просит.

В программе Navisphere браузер живёт в её окне (`navisphere/app`), а движок бота —
отдельным процессом рядом с ним. Читать биржи движок может как и раньше, через
отладочный порт. А вот открывать вкладки через порт нельзя: такая вкладка не видна в
окне и не даёт браузеру закрыться. Поэтому вкладки и перезапуск браузера он просит
у окна — короткими запросами на этом же компьютере.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request

LOG = logging.getLogger(__name__)

BRIDGE_ENV = "NAVISPHERE_APP_BRIDGE"
TOKEN_ENV = "NAVISPHERE_APP_TOKEN"
PARENT_ENV = "NAVISPHERE_APP_PID"
TOKEN_HEADER = "x-navisphere-token"
BRIDGE_TIMEOUT_SECONDS = 10
PARENT_CHECK_SECONDS = 5


def active() -> bool:
    """Движок запущен программой, а не сам по себе."""
    return bool(os.environ.get(BRIDGE_ENV))


def open_tab(url: str) -> bool:
    """Просит окно открыть вкладку. False — окно не ответило."""
    return bool((_call("/tabs/open", {"url": url}) or {}).get("ok"))


def restart_browser() -> bool:
    """Просит окно перезапустить браузер: входы и вкладки сохраняются."""
    return bool((_call("/browser/restart", {}) or {}).get("ok"))


def watch_parent(*, alive=None, stop=os._exit, pause=time.sleep) -> threading.Thread | None:
    """Окно закрылось или упало — движку одному делать нечего, он тоже выходит."""
    raw = os.environ.get(PARENT_ENV, "")
    if not raw.isdigit():
        return None
    parent = int(raw)
    if alive is None:
        import psutil  # noqa: PLC0415 — нужен только в программе

        alive = psutil.pid_exists

    def watch() -> None:
        while alive(parent):
            pause(PARENT_CHECK_SECONDS)
        LOG.info("Окно программы закрылось — останавливаю движок")
        stop(0)

    thread = threading.Thread(target=watch, name="parent-watch", daemon=True)
    thread.start()
    return thread


def _call(path: str, body: dict) -> dict | None:
    base = os.environ.get(BRIDGE_ENV, "").rstrip("/")
    if not base:
        return None
    request = urllib.request.Request(
        base + path, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"content-type": "application/json",
                 TOKEN_HEADER: os.environ.get(TOKEN_ENV, "")})
    try:
        with urllib.request.urlopen(request, timeout=BRIDGE_TIMEOUT_SECONDS) as response:
            return json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        LOG.warning("Окно программы не ответило на %s: %s", path, exc)
        return None
