"""Адрес меню из интернета — на время работы бота.

Меню бот держит у себя, а Telegram открывает мини-приложение только по адресу
из интернета. Cloudflare Tunnel выдаёт такой адрес на время сеанса: пока бот
работает — ссылка живёт, бот закрылся — ссылка умерла вместе с ним.

Страница за этим адресом всё равно спрашивает ключ, который бот придумывает
заново при каждом запуске.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import psutil

LOG = logging.getLogger(__name__)

PROGRAM = "cloudflared"
# Куда программа кладётся при установке: сразу после неё PATH обновляется только
# в новых окнах, а бот уже запущен — поэтому смотрим и напрямую.
KNOWN_PLACES = (
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    "/usr/local/bin/cloudflared",
    "/usr/bin/cloudflared",
    "/opt/homebrew/bin/cloudflared",
)
# Адрес, который cloudflared печатает в вывод, когда туннель поднялся.
ADDRESS = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.trycloudflare\.com", re.I)
DEFAULT_WAIT_SECONDS = 40
STOP_WAIT_SECONDS = 5


def find_address(line: str) -> str:
    """Выхватывает адрес туннеля из строки вывода."""
    match = ADDRESS.search(str(line or ""))
    return match.group(0) if match else ""


def beside_app(program: str = PROGRAM) -> tuple[str, ...]:
    """Копия программы рядом с ботом: её возят вместе с папкой на другой компьютер."""
    folders = [Path.cwd()]
    if getattr(sys, "frozen", False):
        folders.insert(0, Path(sys.executable).resolve().parent)
    return tuple(str(folder / name) for folder in folders
                 for name in (f"{program}.exe", program))


def program_path(program: str = PROGRAM) -> str:
    """Где лежит программа туннеля. Пустая строка — её нет.

    Сначала рядом с ботом (её кладёт туда сборка), потом в PATH, потом там,
    куда её ставит установщик.
    """
    for place in beside_app(program):
        if os.path.isfile(place):
            return place
    found = shutil.which(program)
    if found:
        return found
    for place in KNOWN_PLACES:
        if os.path.exists(place):
            return place
    return ""


def stop_strays(port: int) -> int:
    """Гасит cloudflared прошлых запусков, оставшиеся на нашем порту.

    Окно бота закрыли крестиком — бот не успел погасить туннель, и тот жил дальше.
    Трогаем только cloudflared, который ведёт именно на наш порт.
    """
    target = f"http://127.0.0.1:{port}"
    stopped = 0
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        name = str(process.info.get("name") or "").lower()
        line = [str(part) for part in process.info.get("cmdline") or []]
        if not name.startswith(PROGRAM) or target not in line:
            continue
        try:
            process.terminate()
            stopped += 1
        except psutil.Error as exc:
            LOG.debug("Старый туннель не погас: %s", exc)
    if stopped:
        LOG.info("Погасил туннели прошлых запусков: %s", stopped)
    return stopped


def available(program: str = PROGRAM) -> bool:
    """Установлен ли туннель."""
    return bool(program_path(program))


class Tunnel:
    """Запускает туннель к нашему порту и отдаёт его адрес."""

    def __init__(self, port: int, *, program: str = "",
                 wait_seconds: int = DEFAULT_WAIT_SECONDS,
                 start: Callable | None = None) -> None:
        self.port = port
        self.program = program or program_path() or PROGRAM
        self.wait_seconds = wait_seconds
        self._start = start or _spawn
        self._process = None
        self.address = ""
        # Последняя строка программы перед её выходом: в ней причина отказа.
        self.reason = ""

    def open(self) -> str:
        """Поднимает туннель и возвращает адрес. Пустая строка — не вышло."""
        command = [self.program, "tunnel", "--url", f"http://127.0.0.1:{self.port}",
                   "--no-autoupdate"]
        try:
            self._process = self._start(command)
        except (FileNotFoundError, OSError) as exc:
            LOG.warning("Туннель не запустился (%s): меню останется только на этом "
                        "компьютере", exc)
            return ""

        self.address = self._read_address()
        if self.address:
            LOG.info("Туннель поднят: %s", self.address)
        elif self.reason:
            LOG.warning("Cloudflare не выдал адрес: %s%s", self.reason,
                        " — слишком частые запуски, это пройдёт само"
                        if "429" in self.reason else "")
            self.close()
        else:
            LOG.warning("Туннель не сообщил адрес за %s с — закрываю его",
                        self.wait_seconds)
            self.close()
        return self.address

    def alive(self) -> bool:
        """Жив ли туннель. Оборвался — адрес больше ничего не открывает."""
        process = self._process
        if process is None:
            return False
        try:
            return process.poll() is None
        except Exception:  # noqa: BLE001 — не отвечает, значит мёртв
            return False

    def close(self) -> None:
        """Гасит туннель. Повторный вызов ничего не делает."""
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=STOP_WAIT_SECONDS)
        except Exception:  # noqa: BLE001 — не отпускает по-хорошему
            try:
                process.kill()
            except Exception as exc:  # noqa: BLE001 — и ладно, он уйдёт с ботом
                LOG.debug("Туннель не закрылся: %s", exc)
        self.address = ""

    def _read_address(self) -> str:
        """Ждёт в выводе строку с адресом."""
        stream = getattr(self._process, "stdout", None)
        if stream is None:
            return ""
        deadline = time.monotonic() + self.wait_seconds
        while time.monotonic() < deadline:
            line = stream.readline()
            if not line:
                if self._process.poll() is not None:
                    return ""
                time.sleep(0.2)
                continue
            address = find_address(line)
            if address:
                return address
            if "fail" in line.lower() or " ERR " in line:
                self.reason = line.strip()[:200]
        return ""


def _spawn(command: list[str]):
    """Запускает программу так, чтобы её вывод можно было читать построчно."""
    return subprocess.Popen(  # noqa: S603 — команда собрана нами, не пользователем
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


# Бесплатный туннель иногда отвечает «429 — слишком много запросов»: это
# временно, поэтому пробуем снова, но не чаще чем раз в эти минуты.
RETRY_SECONDS = 600


class TunnelKeeper:
    """Следит, чтобы адрес наружу был, пока бот работает."""

    def __init__(self, port: int, *, retry_seconds: int = RETRY_SECONDS,
                 make: Callable | None = None) -> None:
        self.port = port
        self.retry_seconds = retry_seconds
        self._make = make or (lambda: Tunnel(port=port))
        self._tunnel = None
        self._tried_at: float | None = None

    @property
    def address(self) -> str:
        return getattr(self._tunnel, "address", "") or ""

    def ensure(self, *, now: float | None = None) -> str:
        """Поднимает туннель, если его нет. Возвращает адрес (может быть пустым)."""
        moment = time.time() if now is None else now
        if self._tunnel is not None and self._tunnel.alive():
            return self.address

        if self._tunnel is not None:
            self._tunnel.close()
            self._tunnel = None
        if self._tried_at is not None and moment - self._tried_at < self.retry_seconds:
            return ""

        self._tried_at = moment
        tunnel = self._make()
        address = tunnel.open()
        if address:
            self._tunnel = tunnel
            return address
        return ""

    def close(self) -> None:
        tunnel, self._tunnel = self._tunnel, None
        if tunnel is not None:
            tunnel.close()
