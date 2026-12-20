"""Где на карте концы маршрута — по координатам, которые уже лежат в поисках бирж.

Отдельного списка точек нет: CH держит широту и долготу в параметрах ссылки, Uber —
одной строкой «широта,долгота», Emerge — в списках origins/destinations фильтра,
Arrive — строкой «POINT (долгота широта)». Echo ищет по названию города, и точек у
него нет. Маршрут берёт точки у первой биржи, которая их знает.
"""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import parse_qsl, urlsplit

from .places import parse_point

ENDS = ("origin", "destination")
# Фильтры бирж, которые ищут запросом: где у них список мест каждого конца.
FILTER_LISTS = {"origin": "origins", "destination": "destinations"}
FILTER_POINTS = {"origin": "PickupLocation", "destination": "DropoffLocation"}

Point = tuple[float, float]


def lane_points(source: Mapping[str, Any], lane: Mapping[str, Any]) -> dict[str, Point]:
    """Концы одного направления на бирже: {"origin": (широта, долгота), …} — что известно."""
    found = _from_link(source, str(lane.get("url") or ""))
    lane_filter = lane.get("filter")
    if isinstance(lane_filter, Mapping):
        for end, point in _from_filter(lane_filter).items():
            found.setdefault(end, point)
    return found


def route_points(data: Mapping[str, Any]) -> dict[str, dict[str, list[float]]]:
    """Маршруты с обоими концами на карте: {имя: {"origin": [ш, д], "destination": [ш, д]}}."""
    found: dict[str, dict[str, list[float]]] = {}
    for source in data.get("sources") or []:
        for lane in source.get("lanes") or []:
            name = str(lane.get("name") or "").strip()
            if not name or name in found:
                continue
            points = lane_points(source, lane)
            if all(end in points for end in ENDS):
                found[name] = {end: list(points[end]) for end in ENDS}
    return found


def _from_link(source: Mapping[str, Any], url: str) -> dict[str, Point]:
    keys = source.get("place_keys")
    if not url or not isinstance(keys, Mapping):
        return {}
    params = dict(parse_qsl(urlsplit(url).query))
    found = {}
    for end in ENDS:
        roles = {str(role): name for name, role in dict(keys.get(end) or {}).items()}
        point = None
        if "coord" in roles:
            latitude, _, longitude = str(params.get(roles["coord"]) or "").partition(",")
            point = _point(latitude, longitude)
        if point is None and "lat" in roles and "lng" in roles:
            point = _point(params.get(roles["lat"]), params.get(roles["lng"]))
        if point is not None:
            found[end] = point
    return found


def _from_filter(lane_filter: Mapping[str, Any]) -> dict[str, Point]:
    found = {}
    for end in ENDS:
        places = lane_filter.get(FILTER_LISTS[end])
        if isinstance(places, list) and places and isinstance(places[0], Mapping):
            point = _point(places[0].get("latitude"), places[0].get("longitude"))
            if point is not None:
                found[end] = point
                continue
        location = lane_filter.get(FILTER_POINTS[end])
        if isinstance(location, Mapping):
            point = parse_point(location.get("Geolocation"))
            if point is not None and _point(*point) is not None:
                found[end] = point
    return found


def _point(latitude, longitude) -> Point | None:
    try:
        point = (float(latitude), float(longitude))
    except (TypeError, ValueError):
        return None
    if not (-90 <= point[0] <= 90 and -180 <= point[1] <= 180):
        return None
    return point
