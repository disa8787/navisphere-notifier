"""Общие правила прямо в чате: вес, ставка, порог 🔥 и тихие часы — кнопками.

Те же правила, что в меню бота (`settings.update_rules` / `update_quiet`): они
действуют на все биржи и все маршруты сразу, со следующего поиска. Каждая правка
сохраняется с откатом в истории.
"""

from __future__ import annotations

from pathlib import Path

from .rules import QUIET_HOT_ONLY, QUIET_SILENT
from .settings import read, update_quiet, update_rules

CALLBACK_PREFIX = "rl:"
WEIGHT_STEP = 1_000
RATE_STEP = 0.1


def screen(search_path: Path, note: str = ""):
    """Экран правил: что сейчас и кнопки ➖/➕."""
    from .lane_chat import Screen  # noqa: PLC0415 — общий вид экрана

    current = read(search_path)
    rules, quiet = current["rules"], current["quiet"]
    weight = f"до {rules['max_weight']:,} lb" if rules["max_weight"] else "без ограничения"
    rate = f"от ${rules['min_rate_per_mile']:.2f}/mi" if rules["min_rate_per_mile"] else "любая"
    hot = f"от ${rules['hot_rate_per_mile']:.2f}/mi" if rules["hot_rate_per_mile"] else "выкл"
    night = (f"{quiet['start']}–{quiet['end']}, "
             f"{'только 🔥' if quiet['mode'] == QUIET_HOT_ONLY else 'ничего'}"
             if quiet["enabled"] else "выкл")
    text = ("<b>⚙️ Правила — для всех бирж и маршрутов</b>\n"
            f"Вес: {weight}\nСтавка: {rate}\n🔥 выгодный: {hot}\nТихие часы: {night}\n\n"
            "Действует со следующего поиска. Часы тихого режима — в /menu.")
    rows = [
        [("➖", "w:-"), (f"вес {weight}", "n"), ("➕", "w:+")],
        [("➖", "m:-"), (f"ставка {rate}", "n"), ("➕", "m:+")],
        [("➖", "h:-"), (f"🔥 {hot}", "n"), ("➕", "h:+")],
        [("🌙 Тихие часы: " + ("выключить" if quiet["enabled"] else "включить"), "q"),
         ("Ночью: " + ("только 🔥" if quiet["mode"] == QUIET_HOT_ONLY else "ничего") + " ⇄",
          "Q")],
        [("🧭 Маршруты", "lanes")],
    ]
    markup = {"inline_keyboard": [[{"text": label[:64],
                                    "callback_data": ("ln:l:0" if data == "lanes"
                                                      else CALLBACK_PREFIX + data)}
                                   for label, data in row] for row in rows]}
    return Screen(text=text, markup=markup, note=note)


def press(search_path: Path, data: str):
    """Нажатие кнопки правил → правка и новый экран."""
    action, _, direction = str(data)[len(CALLBACK_PREFIX):].partition(":")
    up = direction == "+"
    current = read(search_path)
    rules, quiet = current["rules"], current["quiet"]
    if action == "w":
        weight = max(0, int(rules["max_weight"] or 0) + (WEIGHT_STEP if up else -WEIGHT_STEP))
        update_rules(search_path, {"max_weight": weight})
        return screen(search_path, f"Вес до {weight:,} lb" if weight else "Вес без ограничения")
    if action in ("m", "h"):
        key = "min_rate_per_mile" if action == "m" else "hot_rate_per_mile"
        value = max(0.0, round(float(rules[key] or 0) + (RATE_STEP if up else -RATE_STEP), 2))
        update_rules(search_path, {key: value})
        return screen(search_path, f"{'Ставка' if action == 'm' else '🔥'}: "
                                   + (f"${value:.2f}/mi" if value else "выкл"))
    if action == "q":
        update_quiet(search_path, {**quiet, "enabled": not quiet["enabled"]})
        return screen(search_path, "Тихие часы выключены" if quiet["enabled"]
                      else f"Тихие часы: {quiet['start']}–{quiet['end']}")
    if action == "Q":
        mode = QUIET_SILENT if quiet["mode"] == QUIET_HOT_ONLY else QUIET_HOT_ONLY
        update_quiet(search_path, {**quiet, "mode": mode})
        return screen(search_path, "Ночью — только 🔥" if mode == QUIET_HOT_ONLY
                      else "Ночью — ничего, утром сводка")
    return screen(search_path)
