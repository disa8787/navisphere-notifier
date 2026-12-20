"""Маршруты прямо в чате: список, карточка маршрута и кнопки под ней.

Маршрут — одно имя направления на нескольких биржах («Dallas, TX → Mundelein, IL»
у CH, Uber, Emerge, Arrive и Echo). В чате им управляют целиком: на каких биржах
искать, радиус, пауза, обратный маршрут, удалить. Кнопки меняют то же сообщение —
экран листается на месте, а не плодит новые сообщения.

Новый маршрут и маршрут на ещё одной бирже идут через очередь заявок
(`routes.json`): города ищет цикл опроса и сам отвечает в чат, что встало.
Остальное (убрать, пауза, радиус) пишется в search.json сразу — действует со
следующего поиска.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import route_ops
from .editing import EDITS
from .errors import ConfigError
from .route_ops import (LAST_ROUTE, NO_CITIES, Board, LastRoute, Route, boards_of,
                        find_route, queued_boards, read_config, route_key, routes_of,
                        waiting_new)
from .telegram import escape

CALLBACK_PREFIX = "ln:"
PAGE_SIZE = 15


@dataclass(frozen=True)
class Screen:
    """Что показать: текст (HTML), кнопки и всплывашка на нажатие."""

    text: str
    markup: dict | None = None
    note: str = ""


# ------------------------------------------------------------------ экраны

def list_screen(search_path: Path, routes_path: Path, *, page: int = 0,
                note: str = "") -> Screen:
    """Все маршруты: коротко текстом и кнопкой на каждый."""
    data = read_config(search_path)
    routes, boards = routes_of(data), boards_of(data)
    names = {board.slug: board.short for board in boards}
    searching = sum(1 for route in routes if not route.paused)
    lines = [f"<b>🧭 Маршруты</b> — {len(routes)} (ищу {searching}"
             + (f", на паузе {len(routes) - searching}" if searching < len(routes) else "")
             + ")"]
    page = min(max(page, 0), max(0, (len(routes) - 1) // PAGE_SIZE))
    # Текстом — только маршруты этой страницы: всё сразу не влезло бы в сообщение.
    for index, route in enumerate(routes[page * PAGE_SIZE:(page + 1) * PAGE_SIZE],
                                  start=page * PAGE_SIZE + 1):
        lines.append(f"{index}. {'⏸ ' if route.paused else ''}{escape(route.name)} — "
                     f"{', '.join(names.get(slug, slug) for slug in route.boards)}"
                     f"{_radius_text(route)}")
    waiting = waiting_new(routes_path, routes)
    if waiting:
        lines.append("⏳ Ставлю: " + "; ".join(escape(item) for item in waiting))
    lines.append("\nНажмите маршрут — биржи, радиус, пауза, удалить. Новый маршрут — "
                 "кнопкой ниже или просто сообщением: <code>Joliet, IL - Laredo, TX</code>")
    return Screen(text="\n".join(lines), markup=_list_buttons(routes, page), note=note)


def route_screen(search_path: Path, routes_path: Path, key: str, *,
                 note: str = "") -> Screen:
    """Карточка маршрута: где ищется, радиус, что ещё ставится."""
    data = read_config(search_path)
    route = find_route(routes_of(data), key)
    if route is None:
        return list_screen(search_path, routes_path, note=note or "Этого маршрута уже нет")
    boards = boards_of(data)
    queued = queued_boards(routes_path, route)
    marks = " · ".join(f"{'✅' if board.slug in route.boards else '➕'} {board.short}"
                       for board in boards)
    lines = [f"<b>🧭 {escape(route.name)}</b>",
             "Статус: " + ("⏸ на паузе — не ищу" if route.paused else "🔎 ищу"),
             f"Биржи: {marks}",
             _ends_line(route)]
    if queued:
        names = {board.slug: board.short for board in boards}
        lines.append("⏳ Ставлю на: " + ", ".join(names.get(slug, slug) for slug in queued)
                     + " — пришлю, когда встанет")
    lines.append("\n✅ — ищу на бирже (нажмите, чтобы убрать), ➕ — поставить и туда.")
    return Screen(text="\n".join(lines), markup=_route_buttons(route, boards), note=note)


def add_screen() -> Screen:
    return Screen(
        text=("<b>➕ Новый маршрут</b>\nНапишите его сообщением, например:\n"
              "<code>Joliet, IL - Laredo, TX</code>\n\nВстанет на все биржи; потом здесь "
              "же можно убрать лишние, поменять радиус. Ссылкой на поиск: "
              "<code>/add ссылка</code>"),
        markup=_keyboard([[("◀ Все маршруты", "l:0")]]))


def _confirm_delete(route: Route, boards: list[Board]) -> Screen:
    names = {board.slug: board.short for board in boards}
    return Screen(
        text=(f"Удалить <b>{escape(route.name)}</b> со всех бирж ("
              f"{', '.join(names.get(slug, slug) for slug in route.boards)})?\n"
              "Вернуть можно в меню бота → настройки → история."),
        markup=_keyboard([[("🗑 Да, удалить", f"X:{route.key}"),
                           ("Отмена", f"r:{route.key}")]]))


# ------------------------------------------------------------------ нажатия

def press(search_path: Path, routes_path: Path, data: str) -> Screen:
    """Нажатие кнопки маршрутов → новый экран (и всплывашка с итогом)."""
    action, _, rest = str(data)[len(CALLBACK_PREFIX):].partition(":")
    if action == "l":
        return list_screen(search_path, routes_path, page=_int(rest))
    if action == "a":
        return add_screen()
    if action == "n":
        return route_screen(search_path, routes_path, rest)
    key, _, extra = rest.partition(":")
    # Проверка («не последний ли маршрут») и правка — под одним замком с другими правками.
    with EDITS:
        config = read_config(search_path)
        route = find_route(routes_of(config), key)
        if route is None:
            return list_screen(search_path, routes_path, note="Этого маршрута уже нет")
        handler = _ACTIONS.get(action)
        if handler is None:
            return route_screen(search_path, routes_path, key)
        return handler(search_path, routes_path, config, route, extra)


def _open(search_path, routes_path, _config, route, _extra) -> Screen:
    return route_screen(search_path, routes_path, route.key)


def _toggle_board(search_path, routes_path, config, route, slug) -> Screen:
    board = next((item for item in boards_of(config) if item.slug == slug), None)
    if board is None:
        return route_screen(search_path, routes_path, route.key, note="Такой биржи нет")
    if slug in route.boards:
        if route.boards == (slug,):
            return _confirm_delete(route, boards_of(config))
        try:
            route_ops.take_off_board(search_path, route.name, slug)
        except LastRoute:
            return route_screen(search_path, routes_path, route.key, note=LAST_ROUTE)
        return route_screen(search_path, routes_path, route.key,
                            note=f"Убрал с {board.short}")
    try:
        route_ops.put_on_board(search_path, routes_path, route, slug)
    except ConfigError:
        return route_screen(search_path, routes_path, route.key, note=NO_CITIES)
    return route_screen(search_path, routes_path, route.key,
                        note=f"Ставлю на {board.short} — пришлю, когда встанет")


def _radius(end: str):
    def change(search_path, routes_path, _config, route, direction) -> Screen:
        new = route_ops.step_radius(search_path, route, end, up=direction == "+")
        word = "откуда" if end == "origin" else "куда"
        return route_screen(search_path, routes_path, route.key,
                            note=f"Радиус {word}: {new} mi — со следующего поиска")
    return change


def _pause(search_path, routes_path, _config, route, _extra) -> Screen:
    if route.paused:
        route_ops.resume(search_path, routes_path, route.name)
        return route_screen(search_path, routes_path, route.key,
                            note="Снова ищу — пришлю лучшее из выдачи")
    try:
        route_ops.pause(search_path, route.name)
    except LastRoute:
        return route_screen(search_path, routes_path, route.key, note=LAST_ROUTE)
    return route_screen(search_path, routes_path, route.key,
                        note="На паузе — не ищу, настройки сохранены")


def _reverse(search_path, routes_path, _config, route, _extra) -> Screen:
    try:
        back, existed = route_ops.reverse(search_path, routes_path, route)
    except ConfigError:
        return route_screen(search_path, routes_path, route.key,
                            note="В имени маршрута нет «откуда → куда»")
    if existed:
        return route_screen(search_path, routes_path, route_key(back), note="Обратный уже есть")
    return route_screen(search_path, routes_path, route.key,
                        note=f"Ставлю «{back}» на все биржи — пришлю, что встало")


def _ask_delete(_search_path, _routes_path, config, route, _extra) -> Screen:
    return _confirm_delete(route, boards_of(config))


def _delete(search_path, routes_path, _config, route, _extra) -> Screen:
    try:
        removed = route_ops.delete(search_path, route.name)
    except LastRoute:
        return route_screen(search_path, routes_path, route.key, note=LAST_ROUTE)
    return list_screen(search_path, routes_path,
                       note=f"Удалил «{route.name}»" if removed else "Маршрута уже не было")


_ACTIONS = {"r": _open, "b": _toggle_board, "o": _radius("origin"),
            "d": _radius("destination"), "p": _pause, "v": _reverse,
            "x": _ask_delete, "X": _delete}


# ------------------------------------------------------------------ подробности

def _miles(value: int | None) -> str:
    return f"{value} mi" if value else "—"


def _ends_line(route: Route) -> str:
    """«Радиус: откуда 150 mi · куда 200 mi»; конец «по штатам» — списком штатов."""
    if not route.states:
        return f"Радиус: откуда {_miles(route.origin)} · куда {_miles(route.destination)}"
    shown = {end: ("штаты " + ", ".join(route.states[end]) if end in route.states
                   else "радиус " + _miles(getattr(route, end)))
             for end in ("origin", "destination")}
    return f"Откуда: {shown['origin']} · куда: {shown['destination']}"


def _radius_text(route: Route) -> str:
    if not (route.origin or route.destination):
        return ""
    return f" · {route.origin or '—'}/{route.destination or '—'} mi"


def _int(text: str) -> int:
    try:
        return max(0, int(text))
    except ValueError:
        return 0


def _list_buttons(routes: list[Route], page: int) -> dict:
    pages = max(1, (len(routes) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages - 1)
    shown = routes[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    rows = [[(("⏸ " if route.paused else "") + route.name, f"r:{route.key}")]
            for route in shown]
    if pages > 1:
        rows.append([("◀", f"l:{(page - 1) % pages}"), (f"{page + 1}/{pages}", "l:" + str(page)),
                     ("▶", f"l:{(page + 1) % pages}")])
    rows.append([("➕ Добавить маршрут", "a"), ("🔄 Обновить", f"l:{page}")])
    return _keyboard(rows)


def _route_buttons(route: Route, boards: list[Board]) -> dict:
    key = route.key
    toggles = [(f"{'✅' if board.slug in route.boards else '➕'} {board.short}",
                f"b:{key}:{board.slug}") for board in boards]
    rows = [toggles[index:index + 3] for index in range(0, len(toggles), 3)]
    # Конец «по штатам» кругом не правится — кнопок радиуса у него нет.
    if "origin" not in route.states:
        rows.append([("➖", f"o:{key}:-"), (f"откуда {_miles(route.origin)}", f"n:{key}"),
                     ("➕", f"o:{key}:+")])
    if "destination" not in route.states:
        rows.append([("➖", f"d:{key}:-"), (f"куда {_miles(route.destination)}", f"n:{key}"),
                     ("➕", f"d:{key}:+")])
    rows.append([("▶️ Искать снова" if route.paused else "⏸ Пауза", f"p:{key}"),
                 ("🔁 Обратный", f"v:{key}")])
    rows.append([("🗑 Удалить", f"x:{key}"), ("◀ Все маршруты", "l:0")])
    return _keyboard(rows)


def _keyboard(rows) -> dict:
    return {"inline_keyboard": [[{"text": text[:64], "callback_data": CALLBACK_PREFIX + data}
                                 for text, data in row] for row in rows]}
