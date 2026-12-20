"""Заявки на новые направления.

Человек пишет «отсюда — туда» в меню или прямо в чат, заявка ложится в очередь,
а ближайший цикл (он начинается сразу) её выполняет: находит города, собирает
поиск под каждую биржу и отвечает в чат.

Координаты городов даёт OpenStreetMap — без входа на биржи. Arrive нужны ещё и
его собственные ключи городов: если Arrive сейчас не в сети, направление сразу
встаёт на остальные биржи, а на Arrive — как только он вернётся.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Mapping

from . import history
from .editing import EDITS
from .errors import ConfigError
from .lane_builder import build_lane, needs_arrive_keys
from .places import Place, find_place, find_place_open, split_name
from .equipment import clean_trailers, clean_weight, with_filters
from .settings import clean_radius, radius_of, route_radius, with_radius
from .state_areas import ENDS, StateArea, area_of, clean_states, parse_states

LOG = logging.getLogger(__name__)

# «Joliet, IL - Laredo, TX», «Chicago → Dallas», «из Чикаго в Даллас».
ROUTE_SPLIT = re.compile(r"\s*(?:→|->|=>|—|–|>|\s-\s|\s+to\s+|\s+в\s+|\s+до\s+)\s*", re.I)
ROUTE_START = re.compile(r"^(?:из|from)\s+", re.I)
LETTERS = re.compile(r"[A-Za-zА-Яа-яЁё]{2,}")
MAX_PLACE_LENGTH = 60
# Сколько раз пробовать заявку, которая падает не по вине города (сбой записи и т. п.).
MAX_ATTEMPTS = 3
NO_ARRIVE_STATES = "по штатам Arrive не ищет"
# Радиус городского конца маршрута «по штатам», если его не выбрали и у биржи его нет.
FALLBACK_RADIUS = 150


def parse_route(text: str) -> tuple[str, str] | None:
    """«Joliet, IL - Laredo, TX» → («Joliet, IL», «Laredo, TX»). Не маршрут — None."""
    raw = " ".join(str(text or "").split())
    if not raw or raw.startswith("/") or len(raw) > 2 * MAX_PLACE_LENGTH:
        return None
    parts = ROUTE_SPLIT.split(ROUTE_START.sub("", raw), maxsplit=1)
    if len(parts) != 2:
        return None
    origin, destination = (part.strip(" ,.;-") for part in parts)
    if not (_placeish(origin) and _placeish(destination)):
        return None
    return origin, destination


def _placeish(text: str) -> bool:
    return (0 < len(text) <= MAX_PLACE_LENGTH and bool(LETTERS.search(text))
            and not re.search(r"\d{3,}", text))


def add_request(path: Path, *, origin: str, destination: str, only=None,
                name: str = "", at=None, radius=None, trailers=None,
                max_weight=None, states=None) -> dict:
    """Ставит заявку в очередь. Повторная заявка о том же — не плодится.

    :param only: поставить только на эти биржи (слаги); None — на все.
    :param name: имя уже существующего маршрута — чтобы на новой бирже оно было тем же.
    :param at: точки с карты {"origin": [широта, долгота], "destination": […]} — тогда
        город не ищется заново по имени.
    :param radius: радиус (дедхед) концов в милях {"origin": N, "destination": N}.
    :param trailers: типы трейлера маршрута (equipment.TRAILERS); None — как у бирж сейчас.
    :param max_weight: свой вес маршрута в фунтах (0 — общий из правил).
    :param states: концы, заданные штатами: {"destination": ["IN", "OH"]} — имя такого
        конца становится «IN, OH».
    """
    by_states = _state_ends(states)
    origin, destination = (", ".join(by_states[end]) if end in by_states else _clean(text)
                           for end, text in zip(ENDS, (origin, destination)))
    if not origin or not destination:
        raise ConfigError("нужны оба города: откуда и куда")
    boards = sorted({str(slug) for slug in only}) if only else []
    extra: dict[str, Any] = {}
    if by_states:
        extra["states"] = {end: list(codes) for end, codes in by_states.items()}
    if at:
        extra["at"] = _points(at, skip=set(by_states))
    if radius:
        extra["radius"] = _radius_ends(radius)
    if trailers:
        extra["trailers"] = list(clean_trailers(trailers))
        extra["max_weight"] = clean_weight(max_weight or 0)

    with EDITS:
        items = pending(path)
        same = next((index for index, item in enumerate(items)
                     if not item.get("resume") and not item.get("deferred")
                     and _same_places(item, origin, destination)), None)
        if same is None:
            item = {"origin": origin, "destination": destination}
            if boards:
                item["only"] = boards
            if name.strip():
                item["name"] = name.strip()
            items.append({**item, **extra})
        else:
            items[same] = {**_widened(items[same], boards), **extra}
        _write(path, items)
    return {"origin": origin, "destination": destination, "only": boards}


def _widened(item: Mapping[str, Any], boards: list[str]) -> dict:
    """Заявка уже ждёт: на часть бирж — дополняем, а «на все» поглощает всё."""
    if not item.get("only"):
        return dict(item)
    wider = sorted(set(item["only"]) | set(boards)) if boards else []
    result = {key: value for key, value in item.items() if key != "only"}
    if wider:
        result["only"] = wider
    return result


def _state_ends(states: Any) -> dict[str, tuple[str, ...]]:
    """Концы, заданные штатами, — проверенные; иначе ConfigError."""
    if not states:
        return {}
    if not isinstance(states, Mapping):
        raise ConfigError("штаты маршрута не поняты")
    return {end: clean_states(states[end]) for end in ENDS if states.get(end)}


def _points(at: Any, *, skip=frozenset()) -> dict:
    """Точки с карты — у каждого городского конца и настоящие, иначе ConfigError.

    :param skip: концы, заданные штатами, — у них точки нет.
    """
    if not isinstance(at, Mapping):
        raise ConfigError("точки маршрута не поняты")
    points = {}
    for end in ENDS:
        if end in skip:
            continue
        value = at.get(end)
        try:
            latitude, longitude = (float(part) for part in value)
        except (TypeError, ValueError) as exc:
            raise ConfigError("точки маршрута не поняты") from exc
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ConfigError("точка маршрута вне карты")
        points[end] = [latitude, longitude]
    return points


def _radius_ends(radius: Any) -> dict:
    """Радиус обоих концов в милях; не число или вне пределов — ConfigError."""
    if not isinstance(radius, Mapping):
        raise ConfigError("радиус — число миль")
    return {end: clean_radius(radius.get(end)) for end in ("origin", "destination")}


def add_resume(path: Path, name: str) -> None:
    """Маршрут снят с паузы: ближайший цикл пришлёт лучшее из выдачи, а не всё подряд."""
    with EDITS:
        items = [item for item in pending(path) if item.get("resume") != name]
        _write(path, items + [{"resume": name}])


def _same_places(item: Mapping[str, Any], origin: str, destination: str) -> bool:
    return (str(item.get("origin") or "").lower() == origin.lower()
            and str(item.get("destination") or "").lower() == destination.lower())


def pending(path: Path) -> list[dict]:
    """Что сейчас ждёт выполнения."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = data.get("requests") if isinstance(data, Mapping) else data
    return [item for item in (items or []) if isinstance(item, Mapping)]


def take_requests(path: Path) -> list[dict]:
    """Забирает все заявки и очищает очередь."""
    with EDITS:
        items = pending(path)
        if items:
            _write(path, [])
    return items


def has_fresh(path: Path) -> bool:
    """Есть ли заявки, которые стоит выполнить прямо сейчас (не отложенные)."""
    return any(not item.get("deferred") for item in pending(path))


def apply_requests(search_path: Path, queue_path: Path, *, client) -> list[dict]:
    """Выполняет заявки. `client` — справочник Arrive или None, если Arrive не в сети.

    Возвращает, что получилось по каждой выполненной. Отложенные части для Arrive
    ждут молча, пока Arrive не вернётся.
    """
    requests = take_requests(queue_path)
    if not requests:
        return []

    done, later = [], []
    for request in requests:
        if request.get("deferred") and client is None:
            later.append(dict(request))
            continue
        try:
            if request.get("resume"):
                done.append(_resumed(search_path, str(request["resume"])))
                continue
            result, rest = _apply_one(search_path, request, client)
        except Exception as exc:  # noqa: BLE001 — заявка не должна пропадать молча
            attempts = int(request.get("attempts") or 0) + 1
            LOG.error("Заявка «%s → %s» не выполнилась (%s/%s): %s", request.get("origin"),
                      request.get("destination"), attempts, MAX_ATTEMPTS, exc)
            if attempts < MAX_ATTEMPTS:
                later.append({**dict(request), "attempts": attempts})
                continue
            result, rest = _failed(request, exc), None
        done.append(result)
        if rest is not None:
            later.append(rest)
    if later:
        with EDITS:
            _write(queue_path, pending(queue_path) + later)
    return done


def _resumed(search_path: Path, name: str) -> dict:
    """Итог для маршрута, снятого с паузы: на каких биржах он снова ищется."""
    boards = [str(source.get("name") or source.get("slug") or "")
              for source in _read(search_path).get("sources") or []
              if source.get("enabled", True)
              and any(str(lane.get("name") or "") == name and not lane.get("paused")
                      for lane in source.get("lanes") or [])]
    return {"name": name, "added": boards, "resumed": True, "skipped": [], "later": [],
            "error": "" if boards else "маршрута больше нет", "finishing": False,
            "quiet": False}


def _failed(request: Mapping[str, Any], exc: Exception) -> dict:
    return {"origin": str(request.get("origin") or ""),
            "destination": str(request.get("destination") or ""),
            "added": [], "skipped": [], "later": [], "finishing": False, "quiet": False,
            "error": f"не получилось записать ({str(exc).splitlines()[0][:150]})"}


def _apply_one(search_path: Path, request: Mapping[str, Any], client):
    """Одна заявка. Возвращает (итог, отложенная часть для Arrive или None)."""
    origin_name = str(request.get("origin") or "")
    destination_name = str(request.get("destination") or "")
    only = {str(slug) for slug in request.get("only") or []}
    result: dict[str, Any] = {"origin": origin_name, "destination": destination_name,
                              "added": [], "skipped": [], "later": [], "missing": [],
                              "error": "",
                              "finishing": bool(request.get("deferred")),
                              "quiet": bool(request.get("quiet"))}
    try:
        keyed, places, unknown = _places(client, origin_name, destination_name,
                                         at=request.get("at"), states=request.get("states"))
    except ConfigError as exc:
        result["error"] = str(exc)
        LOG.warning("Направление «%s → %s» не вышло: %s", origin_name, destination_name, exc)
        return result, None

    origin, destination = places
    # Маршрут ставят на ещё одну биржу — имя то же, что у него уже есть.
    result["name"] = (str(request.get("name") or "").strip()
                      or f"{origin.title} → {destination.title}")

    radius = request.get("radius") if isinstance(request.get("radius"), Mapping) else None
    chosen = ((request["trailers"], int(request.get("max_weight") or 0))
              if request.get("trailers") else None)
    with EDITS:
        waiting = _put_on_boards(search_path, result, only, keyed, places,
                                 existing=bool(request.get("name")), radius=radius,
                                 unknown_to_arrive=unknown, chosen=chosen)
    LOG.info("Направление «%s»: добавлено на %s%s", result["name"],
             ", ".join(result["added"]) or "ни одной бирже",
             f"; позже — {', '.join(result['later'])}" if result["later"] else "")
    rest = None
    if waiting:
        rest = {"origin": origin_name, "destination": destination_name,
                "only": waiting, "deferred": True}
        if result["added"] or request.get("name"):
            # Маршрут уже стоит на других биржах — на Arrive встанет под тем же именем.
            rest["name"] = result["name"]
        if request.get("quiet"):
            rest["quiet"] = True
        if radius:
            rest["radius"] = dict(radius)
        if request.get("states"):
            rest["states"] = dict(request["states"])
        if chosen:
            rest["trailers"], rest["max_weight"] = list(chosen[0]), chosen[1]
    return result, rest


def _put_on_boards(search_path: Path, result: dict, only: set, keyed, places, *,
                   existing: bool = False, radius=None,
                   unknown_to_arrive: str = "", chosen=None) -> list[str]:
    """Ставит маршрут на биржи (под `EDITS`). Возвращает биржи, ждущие Arrive.

    :param existing: маршрут уже есть, его ставят на ещё одну биржу. Пока заявка
        ждала, его могли удалить (тогда не воскрешаем) или поставить на паузу
        (тогда и на новой бирже он встаёт на паузе).
    :param radius: радиус, выбранный на карте, — он важнее того, что уже стоит.
    :param unknown_to_arrive: Arrive ответил, что города с карты не знает (почему) — на
        его биржи маршрут не встаёт и не ждёт.
    """
    data = _read(search_path)
    lanes_now = [lane for source in data.get("sources") or []
                 for lane in source.get("lanes") or []
                 if str(lane.get("name") or "") == result["name"]]
    if existing and not lanes_now:
        result["error"] = "маршрута уже нет — его удалили, пока он ставился"
        return []
    paused = bool(lanes_now) and all(lane.get("paused") for lane in lanes_now)
    changed = False
    waiting: list[str] = []
    for source in data.get("sources") or []:
        slug = str(source.get("slug") or "")
        if only and slug not in only:
            continue
        title = str(source.get("name") or slug)
        if needs_arrive_keys(source) and keyed is None and unknown_to_arrive:
            if source.get("enabled", True):
                result["missing"].append(f"{title}: {unknown_to_arrive}")
            continue
        if needs_arrive_keys(source) and keyed is None:
            result["later"].append(title)
            waiting.append(slug)
            continue
        try:
            lane = build_lane(source, *(keyed if needs_arrive_keys(source) else places))
        except ConfigError:
            result["skipped"].append(title)
            continue
        # Имя маршрута одно на всех биржах — иначе он развалится на два.
        lane = {**lane, "name": result["name"]}
        if paused:
            lane["paused"] = True

        lanes = source.setdefault("lanes", [])
        if any(str(item.get("name") or "") == lane["name"] for item in lanes):
            continue
        # Маршрут уже есть на других биржах — радиус берём оттуда: фильтры везде одни.
        ends = _ends_for(lane, places, radius or route_radius(data, lane["name"]))
        if ends:
            lane = with_radius(lane, ends)
        if chosen:
            # Свой трейлер и вес маршрута — кодами этой биржи (equipment.py).
            lane = with_filters(source, lane, *chosen)
        lanes.append(lane)
        result["added"].append(title)
        changed = True

    if changed:
        history.snapshot(Path(search_path), f"Маршрут «{result['name']}»")
        _write_search(search_path, data)
    return waiting


def _ends_for(lane: Mapping[str, Any], places, ends: Mapping[str, int] | None):
    """Радиус концов лейна. Конец «по штатам» — круг, накрывающий штаты (CH и Uber
    ищут им); у городского конца — выбранный, а нет — как у биржи сейчас."""
    areas = {end: place for end, place in zip(ENDS, places) if isinstance(place, StateArea)}
    if not areas:
        return ends
    own = radius_of(lane)
    return {end: areas[end].miles if end in areas
            else int((ends or {}).get(end) or own.get(end) or FALLBACK_RADIUS)
            for end in ENDS}


def _places(client, origin_name: str, destination_name: str, *, at=None, states=None):
    """Города: справочник Arrive (с его ключами), а без него — OpenStreetMap.

    Возвращает (города с ключами Arrive или None, города для остальных бирж, почему
    Arrive не знает города — или ""). «Не нашёл» от Arrive — это ответ, а не сбой: тогда
    города нет и у других. Точки с карты (`at`) заменяют OpenStreetMap: город там уже
    найден, и если Arrive его не знает — маршрут встаёт на остальные биржи.
    """
    areas = _areas(origin_name, destination_name, at=at, states=states)
    if areas:
        # Arrive по штатам не ищет — маршрут встаёт на остальные биржи.
        return None, tuple(areas.get(end) or _one_place(name, at, end)
                           for end, name in zip(ENDS, (origin_name, destination_name))), \
            NO_ARRIVE_STATES
    mapped = None
    if isinstance(at, Mapping) and at.get("origin") and at.get("destination"):
        mapped = (_place_at(origin_name, at["origin"]),
                  _place_at(destination_name, at["destination"]))
    if client is not None:
        try:
            keyed = (find_place(client, origin_name), find_place(client, destination_name))
            return keyed, keyed, ""
        except ConfigError as exc:
            if mapped is None:
                raise
            LOG.info("Arrive не знает города с карты (%s) — ставлю на остальные биржи", exc)
            return None, mapped, str(exc)
        except Exception as exc:  # noqa: BLE001 — Arrive вылетел: города найдём и без него
            LOG.info("Справочник Arrive не ответил (%s) — ищу города в OpenStreetMap",
                     str(exc).splitlines()[0][:120])
    if mapped is not None:
        return None, mapped, ""
    return None, (find_place_open(origin_name), find_place_open(destination_name)), ""


def _areas(origin_name: str, destination_name: str, *, at=None,
           states=None) -> dict[str, StateArea]:
    """Концы «по штатам»: выбранные на карте или написанные штатами («FL → IN, OH»).

    Конец с точкой с карты — всегда город, даже если зовётся как штат («Indiana, PA»).
    """
    chosen = _state_ends(states)
    points = at if isinstance(at, Mapping) else {}
    found = {}
    for end, name in zip(ENDS, (origin_name, destination_name)):
        codes = chosen.get(end) or (None if points.get(end) else parse_states(name))
        if codes:
            found[end] = area_of(codes)
    return found


def _one_place(name: str, at, end: str) -> Place:
    """Городской конец маршрута «по штатам»: точка с карты или OpenStreetMap."""
    point = at.get(end) if isinstance(at, Mapping) else None
    return _place_at(name, point) if point else find_place_open(name)


def _place_at(name: str, point) -> Place:
    """Город, выбранный на карте: имя оттуда же, координаты — точка.

    Название — как дал справочник («McAllen», а не «Mcallen»): штат разбирает `split_name`.
    """
    city, state = split_name(name)
    if "," in name:
        city = " ".join(name.partition(",")[0].split()) or city
    if not city:
        raise ConfigError("не указан город")
    latitude, longitude = (float(part) for part in point)
    return Place(city=city, state=state, latitude=latitude, longitude=longitude)


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _read(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{path}: файл не читается ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
        raise ConfigError(f"{path}: ожидается объект со списком sources")
    return data


def _write(path: Path, items: list) -> None:
    _save(path, {"updated_at": time.time(), "requests": items})


def _write_search(path: Path, data: Mapping[str, Any]) -> None:
    _save(path, data)


def _save(path: Path, payload: Mapping[str, Any]) -> None:
    """Атомарная запись: при сбое останется прежний файл, а не обрезанный."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
