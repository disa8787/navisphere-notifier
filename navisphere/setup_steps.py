"""Донастройка вкладки под конкретный лейн.

Emerge и Arrive не выносят фильтры в адрес: открытая вкладка восстанавливает
последний поиск, а второе направление задаётся действиями на странице —
развернуть лейн у Emerge, выбрать сохранённый поиск у Arrive.

Шаги выполняются **один раз**, когда бот сам открыл вкладку: повторный прогон
развернул бы лейн обратно.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

LOG = logging.getLogger(__name__)

STEP_TIMEOUT_MS = 15_000
DEFAULT_WAIT_MS = 800
# Предел для «очистить»: страница может не убирать выбранное, и тогда
# бесконечный клик подвесил бы цикл.
MAX_CLEAR_CLICKS = 20


def apply(page, steps: Sequence[Mapping[str, Any]], lane_name: str = "") -> bool:
    """Выполняет шаги настройки. True — все прошли."""
    if not steps:
        return True

    LOG.info("Настраиваю вкладку «%s»: шагов %s", lane_name or "?", len(steps))
    for number, step in enumerate(steps, start=1):
        if not _run_step(page, step, number, lane_name):
            return False
    return True


def _clear_all(page, selector: str) -> None:
    """Убирает всё выбранное: жмёт крестик, пока он есть."""
    for _ in range(MAX_CLEAR_CLICKS):
        locator = page.locator(selector).first
        if not locator.count():
            return
        locator.click(timeout=STEP_TIMEOUT_MS)
        page.wait_for_timeout(300)


def _run_step(page, step: Mapping[str, Any], number: int, lane_name: str) -> bool:
    try:
        if "click" in step:
            page.locator(str(step["click"])).first.click(timeout=STEP_TIMEOUT_MS)
        elif "fill" in step:
            page.locator(str(step["fill"])).first.fill(str(step.get("text", "")),
                                                       timeout=STEP_TIMEOUT_MS)
        elif "type" in step:
            # Поля с подсказками не терпят подстановки целиком: печатаем.
            page.locator(str(step["type"])).first.type(str(step.get("text", "")),
                                                       delay=int(step.get("delay", 80)),
                                                       timeout=STEP_TIMEOUT_MS)
        elif "clear" in step:
            _clear_all(page, str(step["clear"]))
        elif "press" in step:
            page.keyboard.press(str(step["press"]))
        elif "wait" in step:
            page.wait_for_timeout(int(step["wait"]))
            return True
        else:
            LOG.warning("Шаг %s лейна «%s» непонятен: %s", number, lane_name, dict(step))
            return False
    except Exception as exc:  # noqa: BLE001 — вкладка останется как есть, об этом скажем
        LOG.warning("Шаг %s лейна «%s» не выполнен (%s): %s",
                    number, lane_name, dict(step), str(exc).splitlines()[0][:120])
        return False

    page.wait_for_timeout(int(step.get("then_wait", DEFAULT_WAIT_MS)))
    return True
