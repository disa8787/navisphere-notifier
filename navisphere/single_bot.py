"""Один бот на один Telegram-токен: вторая копия не запускается.

21.11.2026 работали сразу два бота: скрытый (из окна настроек) и программа со
встроенным браузером. Telegram отвечал обоим 409, а общий файл памяти они
переписывали друг за другом — статус груза #576150383 «скакал» пять раз за
16 секунд, и каждое «скакание» уходило в чат. Теперь бот при старте берёт замок
по своему токену: пока замок у одной копии, другая сразу выходит и говорит почему.

Замок именованный (Windows) или файловый (Linux): его отпускает сама система,
даже если бот упал, — зависшего замка не бывает.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

LOG = logging.getLogger(__name__)

ERROR_ALREADY_EXISTS = 183
BUSY_TEXT = ("этот бот уже работает в другой копии (программа Navisphere, окно настроек "
             "или консоль NavisphereBot). Два бота на одном токене мешают друг другу в "
             "Telegram — закройте лишнюю копию.")


@dataclass
class Claim:
    """Замок держится, пока жив этот объект или пока его не отпустили."""

    release: Callable[[], None]


def lock_name(token: str) -> str:
    """Имя замка — по отпечатку токена: сам токен в имени не виден."""
    digest = hashlib.sha256(str(token).strip().encode("utf-8")).hexdigest()[:16]
    return "NavisphereBot-" + digest


def claim(token: str, *, take: Callable[[str], Claim | None] | None = None) -> Claim | None:
    """Берёт замок бота. None — замок уже у другой копии."""
    name = lock_name(token)
    taker = take or (_take_mutex if os.name == "nt" else _take_file_lock)
    try:
        return taker(name)
    except OSError as exc:
        # Сломанный замок не должен останавливать поиск грузов.
        LOG.warning("Замок одной копии бота не создан: %s", exc)
        return Claim(release=lambda: None)


def _take_mutex(name: str) -> Claim | None:
    import ctypes  # noqa: PLC0415

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, "Local\\" + name)
    if not handle:
        raise OSError(f"CreateMutexW: {ctypes.get_last_error()}")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return None
    released = []

    def release() -> None:
        if not released:
            released.append(True)
            kernel.CloseHandle(ctypes.c_void_p(handle))

    return Claim(release=release)


def _take_file_lock(name: str) -> Claim | None:
    import fcntl  # noqa: PLC0415 — только не на Windows

    path = Path(tempfile.gettempdir()) / f"{name}.lock"
    handle = open(path, "a+", encoding="utf-8")  # noqa: SIM115 — держим до выхода
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return Claim(release=handle.close)
