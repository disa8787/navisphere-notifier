"""Переход со старой версии: консольный бот уступает место программе, если человек согласен.

Два бота на одном токене мешают друг другу в Telegram, а порт меню достаётся только
одному. Поэтому, если старый бот из этой же папки работает, программа спрашивает, остановить
ли его, и без согласия не запускается. Автозагрузку программа не трогает никогда: её включает
человек скриптом deploy/autostart.ps1.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterable
from pathlib import Path

LOG = logging.getLogger(__name__)

OLD_EXE = "NavisphereBot.exe"
STOP_WAIT_SECONDS = 10


def old_bots(root: Path, *, processes: Iterable | None = None) -> list:
    """Работающие процессы старого бота из этой папки: чужие копии нас не касаются."""
    import psutil  # noqa: PLC0415

    folder = Path(root).resolve()
    found = []
    # Открываем только NavisphereBot.exe из снимка: открывать каждую программу Windows долго.
    for process in (_old_named() if processes is None else processes):
        try:
            if str(process.info.get("name") or "").lower() != OLD_EXE.lower():
                continue
            exe = process.info.get("exe") or process.exe()
            if Path(str(exe or "")).resolve().parent == folder:
                found.append(process)
        except (psutil.Error, OSError) as exc:
            LOG.debug("Процесс не проверился: %s", exc)
    return found


def _old_named():
    """NavisphereBot.exe из снимка процессов, с именем в `info`, как у `process_iter`."""
    import psutil  # noqa: PLC0415

    from .. import bot_control  # noqa: PLC0415

    for pid, name in bot_control.running_names():
        if str(name).lower() != OLD_EXE.lower():
            continue
        try:
            process = psutil.Process(pid)
        except (psutil.Error, OSError):
            continue
        process.info = {"name": name}
        yield process


def running_bots(root: Path) -> list:
    """Другие боты из этой папки: фоновый бот окна настроек, консоль NavisphereBot.cmd."""
    from .. import bot_control  # noqa: PLC0415

    return [process for process in bot_control.bot_processes(root)
            if process.pid != os.getpid()]


def make_way(root: Path, *, ask: Callable[[], bool], processes: Iterable | None = None) -> bool:
    """Освобождает место программе. False — человек оставил другого бота работать.

    :param processes: список процессов для проверки старого exe (в тестах); тогда
        остальные боты не ищутся.
    """
    found = old_bots(root, processes=processes)
    others = running_bots(root) if processes is None else []
    if not found and not others:
        return True
    if not ask():
        return False
    if found:
        _stop(found)
    if others:
        from .. import bot_control  # noqa: PLC0415

        stopped = bot_control.stop(root)
        LOG.info("Другой бот остановлен по согласию человека: процессов %s", stopped)
    return True


def _stop(found: list) -> None:
    import psutil  # noqa: PLC0415

    for process in found:
        try:
            process.terminate()
        except psutil.Error as exc:
            LOG.debug("Старый бот уже остановился: %s", exc)
    psutil.wait_procs(found, timeout=STOP_WAIT_SECONDS)
    LOG.info("Старый бот остановлен по согласию человека: процессов %s", len(found))
