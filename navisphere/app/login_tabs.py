"""Вкладки, оставшиеся на странице входа, — назад к поиску, когда биржа снова читается.

2.12 у CH: вход кончился, вкладки направлений, освежаясь, ушли на `/login`. Бот вошёл в одной
вкладке, а остальные так и показывали страницу входа — человек открывал направление и видел
вход вместо грузов. Теперь окно возвращает такие вкладки на их страницу (биржи или
направления), как только биржа снова читается. Пока биржа ждёт код или не ищет — не трогаем:
там вход ещё нужен.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ..login_pages import looks_like_login
from .tabs_model import BoardPage, Tab, lane_key

# Биржа считается вошедшей, если читалась не раньше стольких секунд назад.
READ_RECENTLY_SECONDS = 120.0
# Одну и ту же вкладку возвращаем не чаще этого: вдруг сайт снова шлёт на вход.
RETURN_EVERY_SECONDS = 120.0


def home_of(tab: Tab, boards: Iterable[BoardPage]) -> str:
    """Где вкладке положено быть: страница биржи или её направления."""
    for board in boards:
        if tab.board and tab.board == board.slug:
            return board.url
        for name, url in board.lanes:
            if tab.lane and tab.lane == lane_key(board.slug, name):
                return url
    return ""


def board_of(tab: Tab, boards: Iterable[BoardPage]) -> BoardPage | None:
    slug = tab.board or tab.lane.split("|", 1)[0]
    return next((board for board in boards if slug and board.slug == slug), None)


def signed_in_boards(status: Mapping, boards: Iterable[BoardPage], *, now: float) -> set[str]:
    """Слаги бирж, которые читаются прямо сейчас и никого не ждут на входе."""
    reads = status.get("reads") or {}
    down = (status.get("down") or {}).get("boards") or {}
    waiting = {str(item.get("slug") or "") for item in status.get("attention") or []
               if isinstance(item, Mapping)}
    fresh = set()
    for board in boards:
        info = reads.get(board.name) or {}
        last = float(info.get("at") or 0) if isinstance(info, Mapping) else 0.0
        if (now - last <= READ_RECENTLY_SECONDS and board.name not in down
                and board.slug not in waiting):
            fresh.add(board.slug)
    return fresh


def to_return(tabs: Iterable[Tab], *, boards: Iterable[BoardPage], awake: Iterable[str],
              status: Mapping, returned: Mapping[str, float], now: float,
              every: float = RETURN_EVERY_SECONDS) -> list[tuple[str, str]]:
    """(вкладка, куда вернуть) — живые вкладки бирж на странице входа у вошедших бирж."""
    boards = list(boards)
    loaded = set(awake)
    ready = signed_in_boards(status, boards, now=now)
    found = []
    for tab in tabs:
        board = board_of(tab, boards)
        if board is None or board.slug not in ready or tab.id not in loaded:
            continue
        if now - float(returned.get(tab.id) or 0) < every:
            continue
        home = home_of(tab, boards)
        if home and not looks_like_login(home, board.login_mark) and looks_like_login(
                tab.url, board.login_mark):
            found.append((tab.id, home))
    return found
