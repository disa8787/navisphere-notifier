"""Вкладки встроенного браузера как данные: без окна, поэтому видно в тестах целиком.

У каждой включённой биржи — своя закреплённая вкладка: через неё движок снимает вход и
обновляет токен. Её нельзя закрыть случайно, и она всегда на месте после перезапуска.
Обычные вкладки человека тоже возвращаются — как в браузере, закрытом с вкладками.

У бирж с `"tabs": {"keep": true}` (CH и Uber) — ещё по вкладке на каждое направление со
ссылкой, как раньше в Chrome бота: смотреть выдачу и бронировать руками. На чтение грузов
они не влияют — движок читает запросами.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import quote_plus

LOG = logging.getLogger(__name__)

BLANK = "about:blank"
SEARCH_URL = "https://www.google.com/search?q="
LOCAL_HOSTS = ("localhost", "127.0.0.1")


def address_of(text: str) -> str:
    """Что написали в адресной строке → адрес: ссылка как есть, остальное — поиск."""
    value = str(text or "").strip()
    if not value:
        return BLANK
    if value.lower().startswith(("http://", "https://", "about:")):
        return value
    if " " not in value and value.lower().startswith(LOCAL_HOSTS):
        return "http://" + value
    if " " not in value and "." in value:
        return "https://" + value
    return SEARCH_URL + quote_plus(value)


@dataclass(frozen=True)
class Tab:
    id: str
    url: str
    title: str = ""
    # Слаг биржи, если вкладка закреплена за ней.
    board: str = ""
    # «слаг|направление», если это вкладка направления биржи.
    lane: str = ""


@dataclass(frozen=True)
class BoardPage:
    """Что нужно знать о бирже, чтобы держать её вкладку."""

    slug: str
    name: str
    url: str
    marks: tuple[str, ...] = ()
    # Направления со ссылкой, которым нужна своя вкладка: (имя, адрес).
    lanes: tuple[tuple[str, str], ...] = ()
    # Сайт входа биржи (`login.page_match`, например Okta): вкладка там — на странице входа.
    login_mark: str = ""


class Tabs:
    """Список вкладок и выбранная. Живёт в потоке окна."""

    def __init__(self, items: Iterable[Tab] = (), active: str = "") -> None:
        self.items: list[Tab] = list(items)
        self.active = active if any(tab.id == active for tab in self.items) else ""
        if not self.active and self.items:
            self.active = self.items[0].id

    def get(self, tab_id: str) -> Tab | None:
        return next((tab for tab in self.items if tab.id == tab_id), None)

    def open(self, url: str = BLANK, *, title: str = "", board: str = "",
             select: bool = True) -> Tab:
        tab = Tab(id=uuid.uuid4().hex[:12], url=url or BLANK, title=title, board=board)
        self.items.append(tab)
        if select or not self.active:
            self.active = tab.id
        return tab

    def close(self, tab_id: str) -> bool:
        """Закрывает вкладку. Вкладку биржи закрыть нельзя: без неё движок её не прочитает."""
        tab = self.get(tab_id)
        if tab is None or tab.board or tab.lane:
            return False
        index = self.items.index(tab)
        self.items.remove(tab)
        if self.active == tab_id:
            near = self.items[min(index, len(self.items) - 1)] if self.items else None
            self.active = near.id if near else ""
        return True

    def select(self, tab_id: str) -> bool:
        if self.get(tab_id) is None:
            return False
        self.active = tab_id
        return True

    def update(self, tab_id: str, *, url: str | None = None, title: str | None = None) -> None:
        tab = self.get(tab_id)
        if tab is None:
            return
        if tab.lane:
            title = None                # у вкладки направления имя — само направление
        changes = {name: value for name, value in (("url", url), ("title", title))
                   if value is not None}
        self.items[self.items.index(tab)] = replace(tab, **changes)

    def of_board(self, slug: str) -> Tab | None:
        return next((tab for tab in self.items if tab.board == slug), None)

    def ensure_boards(self, boards: Iterable[BoardPage]) -> list[Tab]:
        """У каждой биржи есть своя вкладка. Возвращает только что созданные.

        Вкладка биржи, которую выключили или убрали, становится обычной: её можно закрыть.
        """
        boards = list(boards)
        known = {board.slug for board in boards}
        if known:                       # пустой список — настройки не прочитались, не трогаем
            self.items = [replace(tab, board="") if tab.board and tab.board not in known else tab
                          for tab in self.items]
        created = []
        for board in boards:
            if self.of_board(board.slug) is not None or not board.url:
                continue
            created.append(self.open(board.url, title=board.name, board=board.slug,
                                     select=False))
        return created

    def ensure_lanes(self, boards: Iterable[BoardPage]) -> list[Tab]:
        """У каждого направления со ссылкой — своя вкладка рядом с вкладкой биржи.

        Возвращает только что созданные. Направление убрали (или биржу выключили) — его
        вкладка становится обычной: её можно закрыть.
        """
        boards = list(boards)
        wanted = {lane_key(board.slug, name): (board, name, url)
                  for board in boards for name, url in board.lanes}
        if boards:                      # пустой список — настройки не прочитались, не трогаем
            self.items = [replace(tab, lane="") if tab.lane and tab.lane not in wanted else tab
                          for tab in self.items]
        present = {tab.lane for tab in self.items if tab.lane}
        created = []
        for key, (board, name, url) in wanted.items():
            if key in present or not url:
                continue
            tab = Tab(id=uuid.uuid4().hex[:12], url=url, title=lane_title(board, name), lane=key)
            self.items.insert(self._after(board.slug), tab)
            if not self.active:
                self.active = tab.id
            created.append(tab)
        return created

    def _after(self, slug: str) -> int:
        """Куда ставить вкладку направления: за вкладками этой биржи, иначе в конец."""
        own = [index for index, tab in enumerate(self.items)
               if tab.board == slug or tab.lane.startswith(slug + "|")]
        return own[-1] + 1 if own else len(self.items)

    def state(self, awake: Iterable[str] | None = None) -> list[dict]:
        """Вкладки для верхней панели окна. `awake` — у каких страница загружена: остальные
        помечаются спящими (экономия памяти, `tab_sleep`)."""
        loaded = None if awake is None else set(awake)
        items = []
        for tab in self.items:
            item = {"id": tab.id, "title": tab.title or tab.url, "url": tab.url,
                    "board": tab.board, "lane": bool(tab.lane),
                    "pinned": bool(tab.board or tab.lane), "active": tab.id == self.active}
            if loaded is not None:
                item["asleep"] = tab.id not in loaded
            items.append(item)
        return items


SHORT_NAMES = {"C.H. Robinson": "CH", "Uber Freight": "Uber", "Arrive Logistics": "Arrive"}


def lane_key(slug: str, name: str) -> str:
    return f"{slug}|{name}"


def lane_title(board: BoardPage, name: str) -> str:
    """«CH · Dallas, TX → Mundelein, IL» — имя вкладки направления."""
    return f"{SHORT_NAMES.get(board.name, board.name)} · {name}"


def boards_from(sources: Iterable[Mapping]) -> list[BoardPage]:
    """Включённые биржи из search.json."""
    return [BoardPage(slug=str(source.get("slug") or ""),
                      name=str(source.get("name") or source.get("slug") or ""),
                      url=str(source.get("find_loads_url") or ""),
                      marks=tuple(mark for mark in (
                          str(source.get("url_match") or ""),
                          str((source.get("login") or {}).get("page_match") or "")) if mark),
                      lanes=_lane_links(source),
                      login_mark=str((source.get("login") or {}).get("page_match") or ""))
            for source in sources
            if source.get("enabled", True) and source.get("slug")]


def _lane_links(source: Mapping) -> tuple[tuple[str, str], ...]:
    """Направления со ссылкой — только у бирж, которым велено держать вкладки."""
    keep = source.get("tabs") if isinstance(source.get("tabs"), Mapping) else {}
    if not keep.get("keep"):
        return ()
    found = []
    for lane in source.get("lanes") or []:
        if not isinstance(lane, Mapping):
            continue
        name, url = str(lane.get("name") or ""), str(lane.get("url") or "")
        if name and url.lower().startswith(("http://", "https://")):
            found.append((name, url))
    return tuple(found)


def save(path: Path, tabs: Tabs, boards: Iterable[BoardPage] = ()) -> None:
    """Запоминает вкладки. Вкладка биржи откроется заново с адреса биржи — не со страницы
    входа, чей одноразовый адрес к следующему запуску уже устареет."""
    boards = list(boards)
    home = {board.slug: board.url for board in boards}
    # Вкладка направления после перезапуска — снова на своём поиске, а не на открытом грузе.
    home.update({lane_key(board.slug, name): url for board in boards for name, url in board.lanes})
    payload = {"active": tabs.active,
               "tabs": [asdict(replace(tab, url=home.get(tab.board or tab.lane, tab.url)))
                        for tab in tabs.items]}
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        LOG.debug("Вкладки не запомнились: %s", exc)


def load(path: Path) -> Tabs:
    """Вкладки прошлого запуска. Нет файла или он битый — пустой список."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = [Tab(id=str(item["id"]), url=str(item.get("url") or BLANK),
                     title=str(item.get("title") or ""), board=str(item.get("board") or ""),
                     lane=str(item.get("lane") or ""))
                 for item in data.get("tabs") or []]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        LOG.debug("Вкладки прошлого запуска не прочитались: %s", exc)
        return Tabs()
    return Tabs(items, active=str(data.get("active") or ""))
