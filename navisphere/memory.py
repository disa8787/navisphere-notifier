"""Нехватка памяти на компьютере — не сбой бота, а повод сказать человеку, что делать.

Windows отвечает «файл подкачки слишком мал» (WinError 1455), когда вся выделенная
программами память упёрлась в потолок «ОЗУ + файл подкачки». 23.10.2026 так было
из-за игры (11 ГБ). Бот в этот момент не может запустить даже вспомогательный
процесс — ему остаётся подождать и подсказать, кто съел память.
"""

from __future__ import annotations

import logging

LOG = logging.getLogger(__name__)

# ERROR_NOT_ENOUGH_MEMORY, ERROR_OUTOFMEMORY, ERROR_COMMITMENT_LIMIT («файл подкачки мал»).
LOW_MEMORY_CODES = {8, 14, 1455}
SKIP = {"System", "Idle", "Registry", "Memory Compression", "MemCompression"}


def is_low_memory(error: BaseException | None) -> bool:
    """Ошибка (или её причина) — нехватка памяти в системе."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, MemoryError):
            return True
        if isinstance(error, OSError) and getattr(error, "winerror", None) in LOW_MEMORY_CODES:
            return True
        error = error.__cause__ or error.__context__
    return False


def biggest(limit: int = 3) -> list[tuple[str, float]]:
    """Кто сейчас держит больше всего памяти: [(имя, ГБ)], по программам целиком."""
    try:
        import psutil  # noqa: PLC0415 — нужен только здесь
    except ImportError:
        return []
    totals: dict[str, int] = {}
    for process in psutil.process_iter(["name", "memory_info"]):
        try:
            name = process.info.get("name") or ""
            info = process.info.get("memory_info")
            if not name or name in SKIP or info is None:
                continue
            totals[name] = totals.get(name, 0) + int(getattr(info, "private", 0) or info.rss)
        except Exception as exc:  # noqa: BLE001 — процесс исчез, пока считали
            LOG.debug("Память процесса не прочиталась: %s", exc)
    top = sorted(totals.items(), key=lambda item: item[1], reverse=True)[:limit]
    return [(name, round(size / 1024 ** 3, 1)) for name, size in top]


def advice(hogs: list[tuple[str, float]] | None = None) -> str:
    """Текст для чата: что случилось и что сделать."""
    hogs = biggest() if hogs is None else hogs
    who = ", ".join(f"{name} — {size:g} ГБ" for name, size in hogs)
    return ("Windows не дал боту запустить процесс: «файл подкачки слишком мал» — "
            "программы заняли всю память.\n"
            + (f"Больше всего памяти сейчас у: {who}.\n" if who else "")
            + "Закройте тяжёлую программу (например, игру) или увеличьте файл подкачки: "
              "Параметры → Система → О системе → Дополнительные параметры системы → "
              "Быстродействие → Параметры → Дополнительно → Виртуальная память.\n"
              "Бот подождёт и попробует снова сам.")
