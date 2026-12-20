"""Операции с маршрутами — одни и те же для Telegram и для окна программы.

Маршрут — одно имя направления на нескольких биржах («Dallas, TX → Mundelein, IL»
у CH, Uber, Emerge, Arrive и Echo). Здесь его читают из search.json целиком и меняют
целиком: кнопки в чате (`lane_chat`) и страница в окне (`webapi`) только зовут эти
функции, поэтому правила у них общие.

Новый маршрут и маршрут на ещё одной бирже идут через очередь заявок (`routes.json`):
города ищет цикл опроса. Остальное пишется в search.json сразу.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .editing import EDITS
from .equipment import (DEFAULT_TRAILERS, LABELS, clean_trailers, clean_weight,
                        route_filter_of, with_filters)
from .errors import ConfigError
from .lane_editor import remove_route, set_route_paused
from .route_points import route_points
from .routes import add_request, add_resume, pending
from .settings import radius_of, save_config, set_radius
from .state_areas import ENDS, lane_states

ARROW = " → "
# Шаги радиуса кнопками ➖/➕.
RADIUS_STEPS = (25, 50, 75, 100, 125, 150, 175, 200, 250, 300, 350, 400, 450, 500)
# Радиус, если у маршрута он нигде не записан.
DEFAULT_RADIUS = 150
LAST_ROUTE = ("Это последний маршрут, который ищется: без него боту искать нечего. "
              "Сначала добавьте другой.")
NO_CITIES = "В имени маршрута нет «откуда → куда» — не знаю городов"
STATES_END = "Этот конец задан штатами — радиус ему не нужен"


class LastRoute(ConfigError):
    """После этой правки боту стало бы нечего искать."""


@dataclass(frozen=True)
class Board:
    slug: str
    name: str

    @property
    def short(self) -> str:
        """«CH», «Uber», «Arrive» — коротко, чтобы влезло в кнопку."""
        return self.slug.upper() if len(self.slug) <= 3 else (self.name.split() or [self.slug])[0]


@dataclass(frozen=True)
class Route:
    name: str
    boards: tuple[str, ...]
    paused: bool
    origin: int | None
    destination: int | None
    # Концы, заданные штатами: {"destination": ("IN", "OH")}.
    states: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return route_key(self.name)

    @property
    def ends(self) -> tuple[str, str] | None:
        """(«откуда», «куда») из имени «City, ST → City, ST»; иначе None.

        Конец «по штатам» («FL → IN, OH») задан самим маршрутом. А «Mundelein, IL → TX»,
        поставленный ссылкой, городами не задать — такой маршрут ставится только ссылкой.
        """
        parts = [part.strip() for part in self.name.split(ARROW, 1)]
        if len(parts) != 2 or not all(
                end in self.states or ("," in part and part.split(",")[0].strip())
                for end, part in zip(ENDS, parts)):
            return None
        return parts[0], parts[1]

    @property
    def reversed_states(self) -> dict[str, list[str]]:
        """Штаты обратного маршрута: «откуда» и «куда» меняются местами."""
        swap = dict(zip(ENDS, reversed(ENDS)))
        return {swap[end]: list(codes) for end, codes in self.states.items()}


def route_key(name: str) -> str:
    """Короткий ключ маршрута для кнопки: Telegram даёт кнопке всего 64 байта."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


# ------------------------------------------------------------------ чтение

def read_config(search_path: Path) -> dict:
    try:
        data = json.loads(Path(search_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"search.json не читается: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("search.json: ожидался объект")
    return data


def boards_of(data: Mapping[str, Any]) -> list[Board]:
    """Включённые биржи — на них маршрут можно поставить."""
    return [Board(slug=str(source.get("slug") or ""),
                  name=str(source.get("name") or source.get("slug") or ""))
            for source in data.get("sources") or []
            if source.get("enabled", True) and source.get("slug")]


def routes_of(data: Mapping[str, Any]) -> list[Route]:
    """Маршруты по всем включённым биржам: одно имя — один маршрут."""
    found: dict[str, dict] = {}
    for source in data.get("sources") or []:
        if not source.get("enabled", True):
            continue
        slug = str(source.get("slug") or "")
        for lane in source.get("lanes") or []:
            name = str(lane.get("name") or "").strip()
            if not name:
                continue
            entry = found.setdefault(name, {"boards": [], "paused": [], "radius": {},
                                            "states": {}})
            if slug not in entry["boards"]:
                entry["boards"].append(slug)
            entry["paused"].append(bool(lane.get("paused")))
            for end, miles in radius_of(lane).items():
                entry["radius"].setdefault(end, miles)
            for end, codes in lane_states(lane).items():
                entry["states"].setdefault(end, codes)
    return [Route(name=name, boards=tuple(entry["boards"]), paused=all(entry["paused"]),
                  origin=entry["radius"].get("origin"),
                  destination=entry["radius"].get("destination"),
                  states=entry["states"])
            for name, entry in found.items()]


def find_route(routes: list[Route], key: str) -> Route | None:
    return next((route for route in routes if route.key == key), None)


def queued_boards(routes_path: Path, route: Route) -> list[str]:
    """На какие биржи маршрут ещё ставится (заявка в очереди)."""
    queued: list[str] = []
    for item in pending(routes_path):
        if item.get("resume"):
            continue
        name = str(item.get("name") or "") or \
            f"{item.get('origin', '')}{ARROW}{item.get('destination', '')}"
        if name.lower() != route.name.lower():
            continue
        for slug in item.get("only") or ["все биржи"]:
            if slug not in queued and slug not in route.boards:
                queued.append(str(slug))
    return queued


def waiting_new(routes_path: Path, routes: list[Route]) -> list[str]:
    """Новые маршруты, которые ещё в очереди."""
    known = {route.name.lower() for route in routes}
    waiting = []
    for item in pending(routes_path):
        if item.get("resume") or item.get("name"):
            continue
        name = f"{item.get('origin', '')}{ARROW}{item.get('destination', '')}"
        if name.lower() not in known:
            waiting.append(name)
    return waiting


def overview(search_path: Path, routes_path: Path) -> dict:
    """Всё про маршруты для страницы в окне программы."""
    data = read_config(search_path)
    routes = routes_of(data)
    points = route_points(data)
    chosen = _filters_by_route(data)
    common = int((data.get("filters") or {}).get("max_weight") or 0)
    return {
        "boards": [{**asdict(board), "short": board.short} for board in boards_of(data)],
        "routes": [{**asdict(route), "key": route.key, "reversible": route.ends is not None,
                    "queued": queued_boards(routes_path, route),
                    "points": points.get(route.name),
                    **_filters_shown(chosen.get(route.name), common)} for route in routes],
        "waiting": waiting_new(routes_path, routes),
    }


def _filters_by_route(data: Mapping[str, Any]) -> dict:
    found: dict = {}
    for source in data.get("sources") or []:
        for lane in source.get("lanes") or []:
            name = str(lane.get("name") or "").strip()
            chosen = route_filter_of(lane) if name else None
            if chosen is not None:
                found.setdefault(name, chosen)
    return found


def _filters_shown(chosen, common: int) -> dict:
    """Что показать у маршрута: типы трейлера и вес (свой или общий из правил)."""
    trailers = sorted(chosen.trailers, key=lambda kind: list(LABELS).index(kind)) if chosen \
        else list(DEFAULT_TRAILERS)
    own = chosen.max_weight if chosen else 0
    return {"trailers": trailers, "max_weight": own or common, "own_weight": bool(own)}


# ------------------------------------------------------------------ правки


def set_filters(search_path: Path, name: str, *, trailers, max_weight) -> list[str]:
    """Тип трейлера и вес маршрута — на каждой его бирже, её кодами. Возвращает, где."""
    kinds = clean_trailers(trailers)
    weight = clean_weight(max_weight)
    with EDITS:
        data = read_config(search_path)
        changed: list[str] = []
        sources = []
        for source in data.get("sources") or []:
            lanes = []
            for lane in source.get("lanes") or []:
                if str(lane.get("name") or "") == name:
                    lane = with_filters(source, lane, kinds, weight)
                    changed.append(str(source.get("name") or source.get("slug") or ""))
                lanes.append(lane)
            sources.append({**source, "lanes": lanes})
        if not changed:
            raise ConfigError(f"маршрут «{name}» не нашёл")
        said = " + ".join(LABELS[kind] for kind in kinds)
        if weight:
            said += f", до {weight:,} lb".replace(",", " ")
        save_config(search_path, {**data, "sources": sources}, f"Трейлер и вес «{name}»: {said}")
    return changed

def take_off_board(search_path: Path, name: str, slug: str) -> None:
    """Убирает маршрут с одной биржи. Последний ищущийся убрать нельзя."""
    with EDITS:
        _refuse_if_last(read_config(search_path), name, [slug])
        remove_route(search_path, name, [slug])


def put_on_board(search_path: Path, routes_path: Path, route: Route, slug: str) -> None:
    """Ставит маршрут на ещё одну биржу: через очередь, имя остаётся тем же."""
    ends = route.ends
    if ends is None:
        raise ConfigError(NO_CITIES)
    add_request(routes_path, origin=ends[0], destination=ends[1], only=[slug], name=route.name,
                states={end: list(codes) for end, codes in route.states.items()} or None)


def pause(search_path: Path, name: str) -> None:
    with EDITS:
        _refuse_if_last(read_config(search_path), name)
        set_route_paused(search_path, name, True)


def resume(search_path: Path, routes_path: Path, name: str) -> None:
    # Обе записи под одним замком: цикл заберёт заявку, только когда пауза уже снята, —
    # и маршрут придёт «лучшими из выдачи», а не всем подряд.
    with EDITS:
        add_resume(routes_path, name)
        set_route_paused(search_path, name, False)


def delete(search_path: Path, name: str) -> list[str]:
    """Убирает маршрут со всех бирж. Возвращает, откуда убран."""
    with EDITS:
        _refuse_if_last(read_config(search_path), name)
        return remove_route(search_path, name)


def reverse(search_path: Path, routes_path: Path, route: Route) -> tuple[str, bool]:
    """Обратный маршрут: (его имя, уже был). Новый встаёт на все биржи через очередь."""
    ends = route.ends
    if ends is None:
        raise ConfigError(NO_CITIES)
    back = f"{ends[1]}{ARROW}{ends[0]}"
    existing = next((item for item in routes_of(read_config(search_path))
                     if item.name.lower() == back.lower()), None)
    if existing is not None:
        return existing.name, True
    add_request(routes_path, origin=ends[1], destination=ends[0],
                states=route.reversed_states or None)
    return back, False


def step_radius(search_path: Path, route: Route, end: str, *, up: bool) -> int:
    """Радиус одного конца на шаг. Второй конец у каждой биржи остаётся её собственным."""
    if end in route.states:
        raise ConfigError(STATES_END)
    new = next_radius(getattr(route, end) or DEFAULT_RADIUS, up=up)
    set_radius(search_path, route.name, **{end: new})
    return new


def next_radius(miles: int, *, up: bool) -> int:
    if up:
        return next((step for step in RADIUS_STEPS if step > miles), RADIUS_STEPS[-1])
    return next((step for step in reversed(RADIUS_STEPS) if step < miles), RADIUS_STEPS[0])


def by_name(search_path: Path, name: str) -> Route:
    route = next((item for item in routes_of(read_config(search_path)) if item.name == name),
                 None)
    if route is None:
        raise ConfigError(f"маршрута «{name}» уже нет")
    return route


def would_stop_everything(config: Mapping[str, Any], name: str, slugs=None) -> bool:
    """Убрать (или поставить на паузу) маршрут на этих биржах — и искать станет нечего?

    Считаем по лейнам, а не по маршрутам: маршрут может быть на паузе не везде.
    """
    left = 0
    for source in config.get("sources") or []:
        if not source.get("enabled", True):
            continue
        touched = slugs is None or str(source.get("slug") or "") in slugs
        left += sum(1 for lane in source.get("lanes") or []
                    if not lane.get("paused")
                    and not (touched and str(lane.get("name") or "") == name))
    return left <= 0


def _refuse_if_last(config: Mapping[str, Any], name: str, slugs=None) -> None:
    if would_stop_everything(config, name, slugs):
        raise LastRoute(LAST_ROUTE)
