"""Всплывающее «нужен код» на компьютере: биржа ждёт человека на входе.

Движок пишет в status.json `attention` (`navisphere/attention.py`): какая биржа, что нужно
(код, капча, вход руками), с какого времени и на каком сайте страница входа. Окно раз в
секунду смотрит (`LoginAlerts.due`) и показывает уведомление Windows; нажатие открывает
вкладку входа. Пока не вошли — напоминает каждые `REMIND_SECONDS`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from .desktop_alerts import TEXT_LIMIT, TITLE_LIMIT, _cut

REMIND_SECONDS = 10 * 60

WHAT = {
    "code": ("🔐", "нужен код для входа",
             "Нажмите — откроется вкладка входа: введите код там или пришлите его ответом "
             "в Telegram."),
    "captcha": ("🤖", "на входе капча",
                "Нажмите — откроется вкладка входа: пройдите капчу. Бот её не решает."),
    "login": ("🔑", "нужно войти",
              "Бот не смог войти сам. Нажмите — откроется вкладка входа."),
}
STILL = "Пока не войдёте, биржа не ищет."
SHORT = {"code": "Нужен код", "captcha": "Капча", "login": "Нужно войти"}


@dataclass(frozen=True)
class LoginAlert:
    title: str
    text: str
    slug: str
    host: str = ""


def items_of(status: Mapping) -> list[dict]:
    """Просьбы из status.json; кривые строки пропускаем."""
    found = []
    for item in status.get("attention") or []:
        if isinstance(item, Mapping) and item.get("slug") and item.get("kind") in WHAT:
            found.append(dict(item))
    return found


def headline(status: Mapping) -> dict | None:
    """Короткая строка для верхней панели: «Нужен код: Echo». Нет просьб — None."""
    items = items_of(status)
    if not items:
        return None
    first = items[0]
    text = SHORT[first["kind"]] + ": " + ", ".join(
        str(item.get("board") or item["slug"]) for item in items if item["kind"] == first["kind"])
    others = [item for item in items if item["kind"] != first["kind"]]
    if others:
        text += " · ещё " + ", ".join(str(item.get("board") or item["slug"]) for item in others)
    return {"text": text, "slug": first["slug"]}


class LoginAlerts:
    """Какие просьбы пора показать: новые сразу, висящие — раз в `remind_seconds`."""

    def __init__(self, remind_seconds: float = REMIND_SECONDS) -> None:
        self.remind_seconds = float(remind_seconds)
        self._told: dict[tuple[str, str, float], float] = {}

    def due(self, items: Iterable[Mapping], now: float) -> LoginAlert | None:
        current = {(str(item["slug"]), str(item["kind"]), float(item.get("since") or 0)): item
                   for item in items}
        # Вошли — забываем: следующая просьба той же биржи всплывёт сразу.
        self._told = {key: at for key, at in self._told.items() if key in current}
        ready = [key for key in current
                 if key not in self._told or now - self._told[key] >= self.remind_seconds]
        if not ready:
            return None
        self._told.update({key: now for key in ready})
        return alert_of([current[key] for key in ready])


def alert_of(items: list[Mapping]) -> LoginAlert:
    first = items[0]
    if len(items) == 1:
        mark, what, hint = WHAT[first["kind"]]
        title = f"{mark} {first.get('board') or first['slug']}: {what}"
        return LoginAlert(_cut(title, TITLE_LIMIT), _cut(hint + " " + STILL, TEXT_LIMIT),
                          slug=str(first["slug"]), host=str(first.get("host") or ""))
    lines = [f"{WHAT[item['kind']][0]} {item.get('board') or item['slug']}: "
             f"{WHAT[item['kind']][1]}" for item in items]
    lines.append("Нажмите — откроется вкладка входа первой.")
    names = ", ".join(str(item.get("board") or item["slug"]) for item in items)
    return LoginAlert(_cut("🔐 Нужен вход: " + names, TITLE_LIMIT),
                      _cut("\n".join(lines), TEXT_LIMIT),
                      slug=str(first["slug"]), host=str(first.get("host") or ""))
