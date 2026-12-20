"""Экономия памяти браузера программы: какие вкладки держать загруженными, какие усыпить.

Каждая открытая страница биржи — около 185 МБ (замер 21.11: 23 страницы, 4,8 ГБ). Движок
читает биржи через вкладки бирж, а вкладки направлений и обычные нужны только глазам.
Поэтому, как «экономия памяти» в Chrome:

* при запуске сразу загружаются вкладки бирж;
* вкладка, которую не смотрели дольше заданного (`TAB_SLEEP_MINUTES`), засыпает: страница
  выгружается, а вкладка остаётся в полосе и при нажатии грузится заново.

30.11: «вкладки поиска пустые / долго грузятся». Памяти на этом компьютере 64 ГБ, поэтому по
умолчанию сна нет (0): вкладки направлений грузятся следом за вкладками бирж (`preload`), а
скрытые освежаются в фоне (`due_refresh`) — при нажатии выдача уже на экране, без ожидания.

Вкладки бирж не засыпают никогда. Здесь только решения — без окна, поэтому видно в тестах.
"""

from __future__ import annotations

from typing import Iterable, Mapping

from .tabs_model import Tab, Tabs

SETTING = "TAB_SLEEP_MINUTES"
DEFAULT_MINUTES = 0
MAX_MINUTES = 1440


def keeps_awake(tab: Tab) -> bool:
    """Вкладка биржи нужна движку всегда: через неё он читает и держит вход."""
    return bool(tab.board)


def wanted_at_start(tabs: Tabs) -> list[Tab]:
    """Что загрузить при запуске (и после перезапуска браузера)."""
    return [tab for tab in tabs.items if keeps_awake(tab)]


def preload(tabs: Tabs, *, minutes: float) -> list[Tab]:
    """Вкладки направлений — загрузить следом за биржами, если сна нет (иначе — по нажатию)."""
    if minutes > 0:
        return []
    return [tab for tab in tabs.items if tab.lane and not keeps_awake(tab)]


def due_refresh(tabs: Iterable[Tab], *, awake: Iterable[str], visible: str,
                loaded_at: Mapping[str, float], now: float, every: float) -> str | None:
    """Какую скрытую вкладку направления освежить сейчас: самую давнюю старше `every` секунд.

    Вкладку на экране не трогаем (человек смотрит), спящую и ещё не загрузившуюся — тоже.
    """
    loaded = set(awake)
    stale = [(loaded_at[tab.id], tab.id) for tab in tabs
             if tab.lane and not keeps_awake(tab) and tab.id in loaded and tab.id != visible
             and tab.id in loaded_at and now - loaded_at[tab.id] >= every]
    return min(stale)[1] if stale else None


def to_sleep(tabs: Iterable[Tab], *, awake: Iterable[str], visible: str,
             seen_at: Mapping[str, float], now: float, minutes: float) -> list[str]:
    """Какие загруженные вкладки пора усыпить.

    :param awake: у каких вкладок страница сейчас загружена.
    :param visible: вкладка на экране (пусто — открыта панель).
    :param seen_at: когда вкладку в последний раз видели или загрузили; без отметки — не
        трогаем (только что созданная).
    :param minutes: через сколько минут без просмотра усыплять; 0 — никогда.
    """
    if minutes <= 0:
        return []
    loaded = set(awake)
    limit = minutes * 60
    return [tab.id for tab in tabs
            if tab.id in loaded and tab.id != visible and not keeps_awake(tab)
            and tab.id in seen_at and now - seen_at[tab.id] >= limit]


def sleep_minutes(values: Mapping[str, str]) -> float:
    """Минуты из настроек (.env). Пусто или ерунда — по умолчанию; больше суток — сутки."""
    raw = str(values.get(SETTING) or "").strip().replace(",", ".")
    try:
        minutes = float(raw)
    except ValueError:
        return DEFAULT_MINUTES
    if minutes < 0:
        return DEFAULT_MINUTES
    return min(minutes, MAX_MINUTES)
