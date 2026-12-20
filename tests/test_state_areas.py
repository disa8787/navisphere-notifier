"""Конец маршрута «по штатам»: «FL → IN, OH, IL, WI» вместо круга вокруг города.

Echo и Emerge ищут штаты сами, CH и Uber — кругом, накрывающим штаты; лишнее
бот отсеивает по штату в строке груза.
"""

import json

import pytest

from navisphere.distance import keep_near_lane
from navisphere.errors import ConfigError
from navisphere.lane_builder import build_lane
from navisphere.loads import Load
from navisphere.places import Place
from navisphere.routes import add_request, apply_requests, pending
from navisphere.search_config import Lane
from navisphere.settings import set_radius
from navisphere.state_areas import (MAX_COVER_MILES, area_of, clean_states, code_of,
                                    in_states, parse_states, state_in)
from navisphere.us_states_data import STATE_BOXES
from navisphere.us_states_shapes import GEOJSON

from test_lane_builder import CH, UBER

MIDWEST = ("IN", "OH", "IL", "WI")
LAKELAND = Place(city="Lakeland", state="FL", latitude=28.04, longitude=-81.95)

EMERGE = {"slug": "emerge", "name": "Emerge", "graphql": {"kind": "emerge"},
          "lane_filter": {"originDeadhead": 100, "destinationDeadhead": 100,
                          "equipmentTypes": [3]}}
ECHO = {"slug": "echo", "name": "Echo", "graphql": {"kind": "echo"},
        "lane_filter": {"originDeadhead": 100, "destinationDeadhead": 100,
                        "truckType": "Van"}}
ARRIVE = {"slug": "arrive", "name": "Arrive", "lane_filter": {"PickupRadius": 4}}


# ------------------------------------------------------------------ данные

def test_every_lower_state_has_a_box_and_a_shape():
    shapes = json.loads(GEOJSON)["features"]
    assert len(STATE_BOXES) == 49            # 48 штатов и округ Колумбия
    assert {shape["id"] for shape in shapes} == set(STATE_BOXES)
    for _name, south, west, north, east, lat, lng in STATE_BOXES.values():
        assert south < north and west < east
        assert 24 < lat < 50 and -125 < lng < -66


# ------------------------------------------------------------------ разбор

@pytest.mark.parametrize("text, codes", [
    ("IN, OH, IL, WI", MIDWEST),
    ("Indiana, Ohio, Illinois, Wisconsin", MIDWEST),
    ("indiana and ohio", ("IN", "OH")),
    ("IN OH IL", ("IN", "OH", "IL")),
    ("FL", ("FL",)),
    ("Florida", ("FL",)),
    ("New York", ("NY",)),
    ("IN, IN, OH", ("IN", "OH")),
])
def test_states_are_understood(text, codes):
    assert parse_states(text) == codes


@pytest.mark.parametrize("text", [
    "Dallas, TX", "Mundelein, IL", "Indiana, PA", "New York, NY", "Washington, DC",
    "Kansas City", "", "IN, Dallas",
])
def test_cities_are_not_states(text):
    assert parse_states(text) is None


def test_codes_and_names():
    assert code_of("tx") == "TX"
    assert code_of("North Carolina") == "NC"
    assert code_of("Narnia") == ""


def test_states_from_the_map_are_checked():
    assert clean_states(["in", "Ohio"]) == ("IN", "OH")
    with pytest.raises(ConfigError):
        clean_states([])
    with pytest.raises(ConfigError):
        clean_states(["XX"])
    with pytest.raises(ConfigError):
        clean_states(5)


def test_the_state_of_a_load_is_read_from_its_line():
    assert state_in("Dallas, TX (12 mi)") == "TX"
    assert state_in("galesburg, mi ( 130 mi)") == "MI"
    assert state_in("Chicago, IL") == "IL"
    assert state_in("Somewhere") == ""
    assert in_states("Columbus, OH (40 mi)", MIDWEST)
    assert not in_states("Nashville, TN (40 mi)", MIDWEST)
    assert in_states("Unknown place", MIDWEST)      # не прочитался — не теряем


# ------------------------------------------------------------------ круг

def test_the_circle_covers_every_corner_of_every_state():
    area = area_of(MIDWEST)
    assert area.title == "IN, OH, IL, WI"
    assert area.city == "" and area.state == ""
    assert 400 <= area.miles <= 600
    from navisphere.state_areas import _miles
    for code in MIDWEST:
        _n, south, west, north, east, *_ = STATE_BOXES[code]
        for corner in ((south, west), (south, east), (north, west), (north, east)):
            assert _miles((area.latitude, area.longitude), corner) < area.miles


def test_one_state_is_a_small_circle_and_the_circle_has_a_cap():
    assert area_of(["IN"]).miles < 250
    assert area_of(["WA", "FL"]).miles == MAX_COVER_MILES


# ------------------------------------------------------------------ биржи

def test_ch_gets_the_covering_circle_without_city_or_state():
    lane = build_lane(CH, LAKELAND, area_of(MIDWEST))
    assert lane["name"] == "Lakeland, FL → IN, OH, IL, WI"
    assert lane["states"] == {"destination": list(MIDWEST)}
    assert "destinationCity=&" in lane["url"]
    assert "destinationStateProvinceCode=&" in lane["url"]
    assert "originCity=Lakeland" in lane["url"]


def test_uber_one_state_is_searched_as_the_state():
    lane = build_lane(UBER, area_of(["FL"]), area_of(["TX"]))
    assert "pickupLocation=FL%2C+United+States" in lane["url"]
    assert "pickupCity=&" in lane["url"]


def test_emerge_gets_every_state_as_a_spot():
    lane = build_lane(EMERGE, area_of(["FL"]), area_of(MIDWEST))
    spots = lane["filter"]["destinations"]
    assert [spot["state"] for spot in spots] == list(MIDWEST)
    assert all(spot["cities"] == [] for spot in spots)
    assert lane["filter"]["origins"][0]["state"] == "FL"


def test_echo_gets_the_states_list():
    lane = build_lane(ECHO, LAKELAND, area_of(MIDWEST))
    assert lane["filter"]["destination"] == {"states": list(MIDWEST)}
    assert lane["filter"]["origin"] == {"city": "Lakeland", "state": "FL"}


def test_boards_that_cannot_search_states_refuse():
    with pytest.raises(ConfigError):
        build_lane(ARRIVE, LAKELAND, area_of(MIDWEST))
    with pytest.raises(ConfigError):
        build_lane({"name": "X", "city_setup": [{"fill": "{origin}"}]}, LAKELAND,
                   area_of(MIDWEST))


# ------------------------------------------------------------------ отсев

def _load(origin: str, destination: str) -> Load:
    return Load(load_id=origin + destination, origin=origin, destination=destination,
                lane="FL → IN, OH")


def test_loads_outside_the_states_are_dropped():
    lane = Lane.parse({"name": "FL → IN, OH", "states": {"destination": ["IN", "OH"]},
                       "max_miles": {"origin": 0, "destination": 0}}, 0)
    loads = [_load("Miami, FL (10 mi)", "Columbus, OH (300 mi)"),
             _load("Miami, FL (10 mi)", "Nashville, TN (100 mi)"),
             _load("Miami, FL (10 mi)", "Indianapolis, IN (480 mi)")]
    kept = keep_near_lane(loads, 250, lane)
    assert [load.destination.split(",")[0] for load in kept] == ["Columbus", "Indianapolis"]


def test_a_city_end_of_a_states_route_still_keeps_its_radius():
    lane = Lane.parse({"name": "Lakeland, FL → IN", "states": {"destination": ["IN"]},
                       "max_miles": {"origin": 100, "destination": 0}}, 0)
    loads = [_load("Tampa, FL (30 mi)", "Gary, IN (400 mi)"),
             _load("Miami, FL (200 mi)", "Gary, IN (400 mi)")]
    assert [load.origin for load in keep_near_lane(loads, 250, lane)] == ["Tampa, FL (30 mi)"]


# ------------------------------------------------------------------ заявки

@pytest.fixture
def paths(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [CH, UBER, EMERGE, ECHO, ARRIVE]}),
                      encoding="utf-8")
    return search, tmp_path / "routes.json"


def _lanes(search):
    data = json.loads(search.read_text(encoding="utf-8"))
    return {source["slug"]: [lane for lane in source.get("lanes") or []
                             if "→ IN, OH, IL, WI" in lane["name"]]
            for source in data["sources"]}


def test_a_states_route_from_the_map_lands_on_every_board_that_can(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open",
                        lambda name: pytest.fail("город с карты не ищут заново"))
    add_request(queue, origin="Lakeland, FL", destination="ignored",
                at={"origin": [28.04, -81.95]}, radius={"origin": 120, "destination": 100},
                states={"destination": list(MIDWEST)})
    assert pending(queue)[0]["destination"] == "IN, OH, IL, WI"

    [result] = apply_requests(search, queue, client=None)

    assert result["name"] == "Lakeland, FL → IN, OH, IL, WI"
    assert set(result["added"]) == {"C.H. Robinson", "Uber Freight", "Emerge", "Echo"}
    assert result["missing"] == ["Arrive: по штатам Arrive не ищет"]
    lanes = _lanes(search)
    ch_lane = lanes["ch"][0]
    cover = area_of(MIDWEST).miles
    assert ch_lane["max_miles"] == {"origin": 120, "destination": 0}
    assert f"destinationRadiusMiles={cover}" in ch_lane["url"] or "destinationRadius" not in \
        ch_lane["url"]
    assert lanes["emerge"][0]["filter"]["originDeadhead"] == 120
    assert lanes["emerge"][0]["filter"]["destinationDeadhead"] == min(cover, 500)
    assert not lanes["arrive"]


def test_a_states_route_written_as_text(paths):
    search, queue = paths
    add_request(queue, origin="Florida", destination="IN, OH, IL, WI")
    [result] = apply_requests(search, queue, client=None)
    assert result["name"] == "FL → IN, OH, IL, WI"
    ch_lane = _lanes(search)["ch"][0]
    assert ch_lane["states"] == {"origin": ["FL"], "destination": list(MIDWEST)}
    assert ch_lane["max_miles"] == {"origin": 0, "destination": 0}


def test_the_radius_of_a_states_end_does_not_change(paths):
    search, queue = paths
    add_request(queue, origin="Lakeland, FL", destination="x", at={"origin": [28.04, -81.95]},
                radius={"origin": 120, "destination": 100}, states={"destination": ["IN"]})
    apply_requests(search, queue, client=None)
    set_radius(search, "Lakeland, FL → IN", origin=200, destination=50)
    data = json.loads(search.read_text(encoding="utf-8"))
    ch_lane = next(lane for lane in data["sources"][0]["lanes"]
                   if lane["name"] == "Lakeland, FL → IN")
    assert ch_lane["max_miles"] == {"origin": 200, "destination": 0}
    assert f"destinationRadiusMiles={area_of(['IN']).miles}" in ch_lane["url"]
    assert "originRadiusMiles=200" in ch_lane["url"]


def test_a_map_point_named_like_a_state_stays_a_city(paths):
    search, queue = paths
    add_request(queue, origin="Indiana, PA", destination="OH",
                at={"origin": [40.62, -79.15]}, states={"destination": ["OH"]})
    [result] = apply_requests(search, queue, client=None)
    assert result["name"] == "Indiana, PA → OH"


def test_bad_states_are_refused_before_queueing(paths):
    _search, queue = paths
    with pytest.raises(ConfigError):
        add_request(queue, origin="FL", destination="x", states={"destination": ["ZZ"]})
    assert pending(queue) == []


# ------------------------------------------------------------------ маршрут целиком

def test_a_states_route_can_be_reversed_and_put_on_another_board(paths):
    from navisphere import route_ops

    search, queue = paths
    add_request(queue, origin="FL", destination="IN, OH", only=["ch"])
    apply_requests(search, queue, client=None)
    route = route_ops.by_name(search, "FL → IN, OH")
    assert route.states == {"origin": ("FL",), "destination": ("IN", "OH")}
    assert route.ends == ("FL", "IN, OH")

    route_ops.put_on_board(search, queue, route, "echo")
    back, existed = route_ops.reverse(search, queue, route)
    assert (back, existed) == ("IN, OH → FL", False)
    apply_requests(search, queue, client=None)

    names = {route.name: route for route in route_ops.routes_of(
        json.loads(search.read_text(encoding="utf-8")))}
    assert names["FL → IN, OH"].boards == ("ch", "echo")
    assert names["IN, OH → FL"].states == {"origin": ("IN", "OH"), "destination": ("FL",)}


def test_the_radius_buttons_refuse_a_states_end(paths):
    from navisphere import route_ops

    search, queue = paths
    add_request(queue, origin="Lakeland, FL", destination="x", at={"origin": [28.04, -81.95]},
                states={"destination": ["IN"]}, only=["ch"])
    apply_requests(search, queue, client=None)
    route = route_ops.by_name(search, "Lakeland, FL → IN")
    with pytest.raises(ConfigError):
        route_ops.step_radius(search, route, "destination", up=True)
    assert route_ops.step_radius(search, route, "origin", up=True) > 0


def test_the_overview_shows_the_states(paths):
    from navisphere import route_ops

    search, queue = paths
    add_request(queue, origin="FL", destination="IN, OH", only=["ch"])
    apply_requests(search, queue, client=None)
    [shown] = [route for route in route_ops.overview(search, queue)["routes"]
               if route["name"] == "FL → IN, OH"]
    assert shown["states"] == {"origin": ("FL",), "destination": ("IN", "OH")}
    assert shown["reversible"] is True
