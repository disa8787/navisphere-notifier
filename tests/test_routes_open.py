"""Новый маршрут городами — сразу на всех биржах, даже когда Arrive не в сети.

Раньше города искались только через справочник Arrive: пока Arrive не залогинен,
заявки молча лежали в очереди. Теперь город находится через OpenStreetMap, а
Arrive (ему нужны свои ключи городов) получает маршрут, как только вернётся.
"""

import json

import pytest

from navisphere.errors import ConfigError
from navisphere.places import Place, find_place_open
from navisphere.routes import add_request, apply_requests, parse_route, pending

from test_routes import CONFIG, JOLIET, LAREDO, FakeFinder  # общие города и конфиг


def osm(city, state, lat, lon, kind="city"):
    return {"lat": str(lat), "lon": str(lon), "addresstype": kind, "name": city,
            "address": {kind: city, "ISO3166-2-lvl4": f"US-{state}"}}


# ------------------------------------------------------------ OpenStreetMap

def test_a_city_is_found_without_any_board():
    asked = []

    def get(params):
        asked.append(params)
        return [osm("Joliet", "IL", 41.5264, -88.084), osm("Joliet", "MT", 45.48, -108.97)]

    place = find_place_open("joliet, il", get=get)

    assert (place.city, place.state) == ("Joliet", "IL")
    assert (place.latitude, place.longitude) == (41.5264, -88.084)
    assert asked[0]["state"] == "IL" and asked[0]["countrycodes"] == "us"
    assert place.key == "", "ключей Arrive тут нет — их даёт только сам Arrive"


def test_without_a_state_the_best_match_wins():
    place = find_place_open("Laredo", get=lambda _p: [osm("Laredo", "TX", 27.5, -99.5)])

    assert place.title == "Laredo, TX"


def test_a_town_counts_as_a_city():
    place = find_place_open("Mundelein, IL",
                            get=lambda _p: [osm("Mundelein", "IL", 42.26, -88.0, kind="town")])

    assert place.city == "Mundelein"


def test_an_unknown_city_is_explained():
    with pytest.raises(ConfigError, match="не нашёл"):
        find_place_open("Нетуград, ZZ", get=lambda _p: [])


def test_a_silent_service_is_explained():
    import requests

    def broken(_params):
        raise requests.ConnectionError("нет сети")

    with pytest.raises(ConfigError, match="не отвечает"):
        find_place_open("Joliet, IL", get=broken)


# ------------------------------------------------ маршрут без Arrive в сети

@pytest.fixture
def paths(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    return search, tmp_path / "routes.json"


def open_finder(name, **_kwargs):
    plain = {"joliet": JOLIET, "laredo": LAREDO}
    for word, place in plain.items():
        if word in name.lower():
            return Place(city=place.city, state=place.state,
                         latitude=place.latitude, longitude=place.longitude)
    raise ConfigError(f"город «{name}» не нашёл")


def test_without_arrive_the_other_boards_get_the_route_now(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open", open_finder)
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")

    done = apply_requests(search, queue, client=None)

    assert done[0]["added"] == ["C.H. Robinson"]
    assert done[0]["later"] == ["Arrive"], "Arrive не потерян — добавится позже"
    waiting = pending(queue)
    assert waiting == [{"origin": "Joliet, IL", "destination": "Laredo, TX",
                        "only": ["arrive"], "deferred": True,
                        "name": done[0]["name"]}], "на Arrive — под тем же именем"


def test_the_deferred_part_is_finished_when_arrive_is_back(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open", open_finder)
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    apply_requests(search, queue, client=None)

    done = apply_requests(search, queue, client=object())

    assert done[0]["added"] == ["Arrive"]
    assert pending(queue) == []
    data = json.loads(search.read_text(encoding="utf-8"))
    ch = next(s for s in data["sources"] if s["slug"] == "ch")
    assert len(ch["lanes"]) == 2, "CH второй раз не добавляется"


def test_a_deferred_part_waits_quietly_while_arrive_is_away(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open", open_finder)
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    apply_requests(search, queue, client=None)

    done = apply_requests(search, queue, client=None)

    assert done == [], "в чат каждый цикл про это не пишем"
    assert len(pending(queue)) == 1


def test_arrive_trouble_falls_back_to_open_maps(paths, monkeypatch):
    """Arrive вылетел посреди поиска — города всё равно находятся."""
    from navisphere.errors import SessionExpired

    search, queue = paths

    def arrive_finder(_client, _name):
        raise SessionExpired("Okta просит войти")

    monkeypatch.setattr("navisphere.routes.find_place", arrive_finder)
    monkeypatch.setattr("navisphere.routes.find_place_open", open_finder)
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")

    done = apply_requests(search, queue, client=object())

    assert done[0]["added"] == ["C.H. Robinson"] and done[0]["later"] == ["Arrive"]


# --------------------------------------------------------- фраза из чата

@pytest.mark.parametrize("text, expected", [
    ("Joliet, IL - Laredo, TX", ("Joliet, IL", "Laredo, TX")),
    ("Joliet IL → Laredo TX", ("Joliet IL", "Laredo TX")),
    ("Chicago, IL -> Dallas, TX", ("Chicago, IL", "Dallas, TX")),
    ("Chicago, IL — Dallas, TX", ("Chicago, IL", "Dallas, TX")),
    ("Chicago to Dallas", ("Chicago", "Dallas")),
    ("из Chicago в Dallas", ("Chicago", "Dallas")),
    ("Chicago в Dallas", ("Chicago", "Dallas")),
])
def test_a_route_is_read_from_a_phrase(text, expected):
    assert parse_route(text) == expected


@pytest.mark.parametrize("text", ["123456", "спасибо", "/status", "Dallas", "-", "a - "])
def test_other_messages_are_not_routes(text):
    assert parse_route(text) is None


@pytest.mark.parametrize("name, expected", [
    ("Jackson, Mississippi", ("Jackson", "MS")),
    ("Springfield, Missouri", ("Springfield", "MO")),
    ("Albany, New York", ("Albany", "NY")),
    ("Charleston West Virginia", ("Charleston", "WV")),
    ("Joliet, IL", ("Joliet", "IL")),
    ("Laredo TX", ("Laredo", "TX")),
    ("Chicago", ("Chicago", "")),
])
def test_a_state_written_in_full_is_the_right_state(name, expected):
    """Раньше бралось «первые две буквы»: Mississippi → MI, то есть Мичиган."""
    from navisphere.places import split_name

    assert split_name(name) == expected


def test_an_unknown_state_is_explained_not_guessed():
    from navisphere.errors import ConfigError
    from navisphere.places import split_name

    with pytest.raises(ConfigError, match="двумя буквами"):
        split_name("Foo, Narnia")
