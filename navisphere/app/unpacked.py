"""Программа одним файлом: убрать распаковки прошлых запусков.

Exe одним файлом при запуске распаковывает себя во временную папку `_MEI…` (~120 МБ) и
удаляет её при выходе. Если программу закрыли диспетчером задач или выключили компьютер,
папка остаётся. При запуске убираем такие папки — только свои (в них лежит значок программы)
и только те, которыми никто не пользуется.

Занята ли папка, видно по python3*.dll: пока копия программы работает, её DLL загружена и
Windows не даёт её удалить. Переименование папки этого не показывает — загруженная DLL
переименовать папку не мешает, а удалить незанятые файлы живой копии было бы бедой.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from ..install_home import single_file

LOG = logging.getLogger(__name__)

PREFIX = "_MEI"
# Наш знак внутри распаковки: без него папка — чужой программы.
MARK = ("assets", "navisphere.ico")
# Моложе этого — не трогаем: так распаковывается вторая копия (двойной щелчок), которая
# ещё не загрузила Python и потому кажется свободной. Остаток уберёт следующий запуск.
FRESH_SECONDS = 600


def tidy() -> list[Path]:
    """Убирает за прошлыми запусками. Только у программы одним файлом — у других нечего."""
    if not getattr(sys, "frozen", False):
        return []
    own = Path(getattr(sys, "_MEIPASS", "") or Path(sys.executable).parent)
    if not single_file(Path(sys.executable).resolve().parent):
        return []      # сборка папкой: распаковки нет
    removed = sweep(Path(tempfile.gettempdir()), own=own)
    if removed:
        LOG.info("Убрал распаковки прошлых запусков: %s", ", ".join(path.name for path in removed))
    return removed


def sweep(temp: Path, *, own: Path | None) -> list[Path]:
    """Удаляет свои незанятые папки `_MEI…` в `temp`. Возвращает удалённые."""
    removed = []
    mine = own.resolve() if own is not None else None
    young = time.time() - FRESH_SECONDS
    try:
        candidates = sorted(Path(temp).glob(PREFIX + "*"))
    except OSError as exc:
        LOG.debug("Временную папку не прочитал: %s", exc)
        return []
    for folder in candidates:
        try:
            if not folder.is_dir() or folder.resolve() == mine or folder.stat().st_mtime > young:
                continue
            if not folder.joinpath(*MARK).is_file() or _in_use(folder):
                continue
        except OSError:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            removed.append(folder)
    return removed


def _in_use(folder: Path) -> bool:
    """Работающая копия держит свою python311.dll — удалить её Windows не даст.

    Пробуем только DLL самого Python (python311.dll, не python3.dll): её грузит любая живая
    копия, а удалённой она уже никому не нужна — значит, и вся папка тоже.
    """
    for library in folder.glob("python3?*.dll"):
        try:
            os.remove(library)
        except OSError:
            return True
    return False
