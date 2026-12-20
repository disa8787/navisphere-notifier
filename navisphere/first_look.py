"""Первый взгляд на только что добавленный маршрут.

Новый маршрут сразу приносит всю текущую выдачу — бывает и сорок грузов. Чтобы
не завалить чат, бот присылает лучшие по ставке за милю, остальные молча
запоминает и пишет, сколько их было. Дальше по маршруту приходят только новые.
"""

from __future__ import annotations

from typing import Iterable

from .loads import Load
from .rules import rate_per_mile

FIRST_LOOK_LIMIT = 10


def first_look(fresh: list[Load], routes: Iterable[str], *,
               limit: int = FIRST_LOOK_LIMIT) -> tuple[list[Load], list[Load], list[str]]:
    """Возвращает (что прислать, что молча запомнить, что сказать в чат)."""
    names = [name for name in dict.fromkeys(routes) if name]
    if not names:
        return list(fresh), [], []

    wanted = set(names)
    to_send = [load for load in fresh if load.lane not in wanted]
    quiet: list[Load] = []
    notes: list[str] = []
    for name in names:
        group = [load for load in fresh if load.lane == name]
        if not group:
            notes.append(f"📋 «{name}»: сейчас грузов нет — пришлю, как только появятся.")
            continue
        ranked = sorted(group, key=lambda load: rate_per_mile(load) or 0.0, reverse=True)
        to_send.extend(ranked[:limit])
        quiet.extend(ranked[limit:])
        if len(group) > limit:
            notes.append(f"📋 «{name}»: сейчас в выдаче {len(group)} груз(ов). Присылаю "
                         f"{limit} лучших по ставке за милю, остальные запомнил — "
                         "дальше только новые.")
        else:
            notes.append(f"📋 «{name}»: сейчас в выдаче {len(group)} груз(ов) — присылаю. "
                         "Дальше только новые.")
    return to_send, quiet, notes
