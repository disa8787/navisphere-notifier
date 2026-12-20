"""Настройка вывода логов — общая для CLI и для exe."""

from __future__ import annotations

import logging
import sys

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
CONSOLE_FORMAT = "%(asctime)s  %(message)s"
TIME_FORMAT = "%H:%M:%S"


def setup_logging(level: str, *, compact: bool = False) -> None:
    """Лог в stdout.

    :param compact: короткий формат для окна exe, где важен сам факт события,
        а не имя модуля.
    """
    # Консоль Windows живёт в cp866/cp1251: символы вроде «→» в именах лейнов
    # иначе роняют строку лога UnicodeEncodeError вместо вывода.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    resolved = getattr(logging, level, logging.INFO)
    logging.basicConfig(
        level=resolved,
        format=CONSOLE_FORMAT if compact else FORMAT,
        datefmt=TIME_FORMAT if compact else None,
        stream=sys.stdout,
    )
    # basicConfig ничего не делает, если обработчик уже есть (второй вызов из
    # launcher, pytest) — уровень всё равно должен примениться.
    logging.getLogger().setLevel(resolved)
